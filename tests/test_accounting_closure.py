"""
Tests for SQLite persistence, reversible migrations, cancelled/error job
accounting, and end-of-day closure workflow.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

import core.accounting as accounting_mod
from core.accounting import AccountingStore, get_accounting_store
from tests.test_server import make_test_environment, solve_pow


def _upload_sample_pdf(client, state, copies: int = 1, color: bool = False) -> str:
    token = state.qr_manager.current_token()
    ch = state.pow_manager.generate_challenge()
    nonce = solve_pow(ch["challenge"], ch["difficulty"])
    pdf_bytes = (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
        b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
        b"0000000058 00000 n \n0000000115 00000 n \n"
        b"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n188\n%%EOF"
    )
    res = client.post(
        "/api/upload",
        data={
            "token": token,
            "pow_challenge": ch["challenge"],
            "pow_nonce": str(nonce),
            "copies": str(copies),
            "color": "true" if color else "false",
        },
        files={"file": ("sample.pdf", pdf_bytes, "application/pdf")},
    )
    assert res.status_code == 200, res.text
    return res.json()["job_id"]


class TestSqlitePersistenceAndMigrations:
    """Verify SQLite persistence, ZEROPRINT_DB_PATH, backup, and rollback."""

    def test_sqlite_persistence_across_restarts(self, tmp_path: Path) -> None:
        db_file = tmp_path / "zeroprint_test.db"
        store1 = AccountingStore(db_path=db_file)
        store1.record_transaction(
            job_id="persist-1",
            tag="#01",
            mono_sheets=4,
            color_sheets=1,
            total_sheets=5,
            price=11.00,
            payment_method="cash",
            pages=5,
            duplex=True,
            copies=1,
            status="completed",
        )
        store1.close()

        store2 = AccountingStore(db_path=db_file)
        try:
            report = store2.get_daily_report()
            assert report["total_jobs"] == 1
            assert report["total_revenue"] == 11.00
            history = store2.get_history(limit=10)
            assert len(history) == 1
            assert history[0]["job_id"] == "persist-1"
            assert history[0]["duplex"] is True
            assert history[0]["copies"] == 1
            assert history[0]["status"] == "completed"
        finally:
            store2.close()

    def test_get_accounting_store_respects_env_var(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_db = tmp_path / "env_accounting.db"
        monkeypatch.setenv("ZEROPRINT_DB_PATH", str(env_db))
        old_singleton = accounting_mod._global_accounting_store
        accounting_mod._global_accounting_store = None
        try:
            store = get_accounting_store()
            assert Path(store._db_path) == env_db
            assert env_db.exists()
            store.close()
        finally:
            accounting_mod._global_accounting_store = old_singleton

    def test_migration_creates_backup_and_supports_rollback(
        self, tmp_path: Path
    ) -> None:
        db_file = tmp_path / "mig_test.db"
        # Pre-seed an existing non-empty SQLite file without schema_migrations
        seed_conn = sqlite3.connect(db_file)
        seed_conn.execute("CREATE TABLE legacy_note (id INTEGER PRIMARY KEY, txt TEXT)")
        seed_conn.execute("INSERT INTO legacy_note (txt) VALUES ('existing')")
        seed_conn.commit()
        seed_conn.close()

        store = AccountingStore(db_path=db_file)
        try:
            bak_file = Path(f"{db_file}.bak")
            assert bak_file.exists()
            assert store._table_exists("job_records")
            assert store._table_exists("daily_closures")

            # Rollback migration 1
            rolled_back = store.rollback_migration(1)
            assert rolled_back is True
            assert not store._table_exists("job_records")
            assert not store._table_exists("daily_closures")
            # Rolling back again returns False
            assert store.rollback_migration(1) is False
        finally:
            store.close()


class TestCancelledAndErrorRecording:
    """Verify cancelled and error jobs are recorded with 0 price and excluded from revenue."""

    def test_cancelled_and_error_do_not_add_revenue(self) -> None:
        store = AccountingStore()
        store.record_transaction(
            job_id="ok-1",
            tag="#01",
            mono_sheets=2,
            color_sheets=0,
            total_sheets=2,
            price=3.00,
            status="completed",
        )
        c_rec = store.record_transaction(
            job_id="can-1",
            tag="#02",
            mono_sheets=5,
            color_sheets=0,
            total_sheets=5,
            price=99.00,  # forced to 0.0
            status="cancelled",
        )
        e_rec = store.record_transaction(
            job_id="err-1",
            tag="#03",
            mono_sheets=0,
            color_sheets=2,
            total_sheets=2,
            price=50.00,  # forced to 0.0
            status="error",
        )
        assert c_rec["price"] == 0.0
        assert e_rec["price"] == 0.0

        report = store.get_daily_report()
        assert report["total_jobs"] == 1
        assert report["total_revenue"] == 3.00
        assert report["total_sheets"] == 2

        history = store.get_history(limit=10)
        statuses = {h["job_id"]: h["status"] for h in history}
        assert statuses == {"ok-1": "completed", "can-1": "cancelled", "err-1": "error"}

    def test_cancel_job_and_bundle_and_spooler_error_api(self) -> None:
        client, state, _ = make_test_environment()
        state.accounting.reset_daily_ledger()

        # 1. Cancel single job
        j1 = _upload_sample_pdf(client, state, copies=1)
        res_cancel = client.delete(f"/api/jobs/{j1}")
        assert res_cancel.status_code == 200

        # 2. Spooler error during print
        j2 = _upload_sample_pdf(client, state, copies=1)
        with patch.object(
            state.spooler, "print_pdf", side_effect=RuntimeError("Spooler down")
        ):
            res_err = client.post(
                f"/api/kiosk/jobs/{j2}/print",
                json={"printer": "DeskJet", "price": 10.0, "payment_method": "cash"},
            )
            assert res_err.status_code == 502

        status = state.accounting.get_closure_status()
        assert status["summary"]["completed_jobs"] == 0
        assert status["summary"]["cancelled_jobs"] == 1
        assert status["summary"]["error_jobs"] == 1
        assert status["summary"]["system_revenue"] == 0.0


class TestDailyClosureWorkflow:
    """Verify end-of-day closure, locking, discrepancy note, and previous unclosed day."""

    def test_close_day_note_required_and_multiple_closures_allowed(self) -> None:
        client, state, _ = make_test_environment()
        state.accounting.reset_daily_ledger()
        today_str = datetime.now().strftime("%Y-%m-%d")

        # Shift 1 (e.g. 13:15 midday closure)
        state.accounting.record_transaction(
            job_id="c-1",
            tag="#01",
            mono_sheets=4,
            color_sheets=0,
            total_sheets=4,
            price=10.00,
            status="completed",
        )

        # Discrepancy without note -> 400
        res_no_note = client.post(
            "/api/kiosk/accounting/closure",
            json={"date": today_str, "counted_amount": 8.00, "note": "   "},
        )
        assert res_no_note.status_code == 400

        # Discrepancy with note -> 200
        res_ok = client.post(
            "/api/kiosk/accounting/closure",
            json={
                "date": today_str,
                "counted_amount": 8.00,
                "note": "2 TL bozuk para eksik",
            },
        )
        assert res_ok.status_code == 200
        data = res_ok.json()
        assert data["closure"]["difference"] == -2.00
        assert data["closure"]["system_revenue"] == 10.00
        assert data["closure"]["counted_amount"] == 8.00
        assert "GÜN SONU KAPANIŞ FİŞİ" in data["receipt_text"]
        assert state.accounting.is_day_locked(today_str) is True

        # Shift 2 (e.g. 20:00 evening closure on the same day after new jobs)
        state.accounting.record_transaction(
            job_id="c-2",
            tag="#02",
            mono_sheets=0,
            color_sheets=2,
            total_sheets=2,
            price=25.00,
            status="completed",
        )
        status_before_second = client.get(
            f"/api/kiosk/accounting/closure/status?date={today_str}"
        ).json()
        assert status_before_second["is_closed"] is False
        assert status_before_second["closure_count"] == 1
        assert status_before_second["summary"]["completed_jobs"] == 1
        assert status_before_second["summary"]["system_revenue"] == 25.00

        res_second = client.post(
            "/api/kiosk/accounting/closure",
            json={"date": today_str, "counted_amount": 25.00, "note": ""},
        )
        assert res_second.status_code == 200
        data2 = res_second.json()
        assert data2["closure"]["system_revenue"] == 25.00
        assert data2["closure"]["completed_jobs"] == 1
        assert data2["closure"]["difference"] == 0.0

        # Closing again with 0 new jobs (e.g. quiet evening) also succeeds
        res_third = client.post(
            "/api/kiosk/accounting/closure",
            json={"date": today_str, "counted_amount": 0.0, "note": ""},
        )
        assert res_third.status_code == 200
        assert res_third.json()["closure"]["system_revenue"] == 0.0

        summary = client.get("/api/kiosk/accounting/summary?period=today").json()
        assert summary["revenue"] == 35.00
        assert len(summary["closures"]) == 3

    def test_after_closure_job_marking_reopens_shift_until_next_closure(self) -> None:
        store = AccountingStore()
        today_str = datetime.now().strftime("%Y-%m-%d")

        store.record_transaction("pre-1", "#01", 2, 0, 2, 5.00, status="completed")
        store.close_day(today_str, counted_amount=5.00, note="")

        status_immediately = store.get_closure_status(today_str)
        assert status_immediately["is_closed"] is True
        assert status_immediately["closure_count"] == 1
        assert status_immediately["after_closure_jobs"] == 0

        # Record a job after first closure -> day opens for the next closure
        after_rec = store.record_transaction(
            "post-1", "#02", 1, 0, 1, 2.00, status="completed"
        )
        assert after_rec["after_closure"] is True

        status = store.get_closure_status(today_str)
        assert status["is_closed"] is False
        assert status["closure_count"] == 1
        assert status["after_closure_jobs"] == 1
        assert status["summary"]["completed_jobs"] == 1
        assert status["summary"]["system_revenue"] == 2.00

        # Second closure closes post-1 and resets after_closure_jobs to 0
        second = store.close_day(today_str, counted_amount=2.00, note="")
        assert second["closure"]["system_revenue"] == 2.00
        status_after_second = store.get_closure_status(today_str)
        assert status_after_second["is_closed"] is True
        assert status_after_second["closure_count"] == 2
        assert status_after_second["after_closure_jobs"] == 0

    def test_unclosed_previous_date_detection(self) -> None:
        store = AccountingStore()
        yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        today_str = datetime.now().strftime("%Y-%m-%d")

        # Insert a job record for yesterday directly
        store._conn.execute(
            """
            INSERT INTO job_records (
                job_id, tag, pages, mono_sheets, color_sheets, total_sheets,
                price, payment_method, status, timestamp, date_str, time_str, hour
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "y-1",
                "#01",
                2,
                2,
                0,
                2,
                3.00,
                "cash",
                "completed",
                1700000000.0,
                yesterday_str,
                "12:00:00",
                12,
            ),
        )
        store._conn.commit()
        store._load_records_from_db()

        status_before = store.get_closure_status(today_str)
        assert status_before["unclosed_previous_date"] == yesterday_str

        # Close yesterday
        store.close_day(yesterday_str, counted_amount=3.00, note="")
        status_after = store.get_closure_status(today_str)
        assert status_after["unclosed_previous_date"] is None

    def test_clear_history_preserves_summary_and_reports(self, tmp_path: Path) -> None:
        client, state, _ = make_test_environment()
        state.accounting.reset_daily_ledger()

        state.accounting.record_transaction(
            job_id="hist-1",
            tag="#11",
            mono_sheets=3,
            color_sheets=0,
            total_sheets=3,
            price=4.50,
            status="completed",
        )
        state.accounting.record_transaction(
            job_id="hist-2",
            tag="#12",
            mono_sheets=0,
            color_sheets=2,
            total_sheets=2,
            price=10.00,
            status="completed",
        )

        # Delete single history item via API
        del_one = client.delete("/api/kiosk/history/hist-1")
        assert del_one.status_code == 200
        assert del_one.json()["cleared_count"] == 1

        history_after_one = client.get("/api/kiosk/history").json()
        assert [h["job_id"] for h in history_after_one] == ["hist-2"]

        # Deleting missing item returns 404
        del_missing = client.delete("/api/kiosk/history/nonexistent")
        assert del_missing.status_code == 404

        # Clear all visible history via API
        del_all = client.delete("/api/kiosk/history")
        assert del_all.status_code == 200
        assert del_all.json()["cleared_count"] == 1
        assert client.get("/api/kiosk/history").json() == []

        # Underlying daily report & period summary remain intact
        rep = state.accounting.get_daily_report()
        assert rep["total_jobs"] == 2
        assert rep["total_revenue"] == 14.50
        summary = state.accounting.get_summary_report(period="today")
        assert summary["job_count"] == 2
        assert summary["revenue"] == 14.50

        # Persistence across store reload
        db_file = tmp_path / "hist_persist.db"
        s1 = AccountingStore(db_path=db_file)
        s1.record_transaction(
            job_id="p-1",
            tag="#01",
            mono_sheets=2,
            color_sheets=0,
            total_sheets=2,
            price=3.0,
            status="completed",
        )
        assert s1.clear_history() == 1
        s1.close()

        s2 = AccountingStore(db_path=db_file)
        try:
            assert s2.get_history() == []
            assert s2.get_summary_report(period="today")["revenue"] == 3.0
        finally:
            s2.close()

    def test_daily_report_resets_after_closure_and_tracks_post_closure(self) -> None:
        client, state, _ = make_test_environment()
        state.accounting.reset_daily_ledger()
        today_str = datetime.now().strftime("%Y-%m-%d")

        state.accounting.record_transaction(
            job_id="shift1-1",
            tag="#21",
            mono_sheets=10,
            color_sheets=0,
            total_sheets=10,
            price=15.00,
            status="completed",
        )
        assert (
            client.get("/api/kiosk/accounting/report").json()["total_revenue"] == 15.00
        )

        # Close day -> Bugünkü Kasa resets to 0
        close_res = client.post(
            "/api/kiosk/accounting/closure",
            json={"date": today_str, "counted_amount": 15.00, "note": ""},
        )
        assert close_res.status_code == 200

        after_close_report = client.get("/api/kiosk/accounting/report").json()
        assert after_close_report["total_revenue"] == 0.0
        assert after_close_report["total_jobs"] == 0
        assert after_close_report["total_sheets"] == 0

        # Post-closure job starts counting fresh in active Bugünkü Kasa
        state.accounting.record_transaction(
            job_id="shift2-1",
            tag="#22",
            mono_sheets=0,
            color_sheets=1,
            total_sheets=1,
            price=5.00,
            status="completed",
        )
        post_report = client.get("/api/kiosk/accounting/report").json()
        assert post_report["total_revenue"] == 5.00
        assert post_report["total_jobs"] == 1

        # Özet & Raporlar keeps full day total (15 + 5 = 20)
        summary = client.get("/api/kiosk/accounting/summary?period=today").json()
        assert summary["revenue"] == 20.00
        assert summary["job_count"] == 2

    def test_close_day_rejects_nan_inf_and_negative_amounts(self) -> None:
        store = AccountingStore()
        today_str = datetime.now().strftime("%Y-%m-%d")
        for bad_val in (float("nan"), float("inf"), float("-inf"), -1.0, "not-a-num"):
            with pytest.raises(ValueError, match="INVALID_AMOUNT"):
                store.close_day(today_str, counted_amount=bad_val, note="test")  # type: ignore[arg-type]

    def test_after_closure_jobs_counts_only_completed(self) -> None:
        store = AccountingStore()
        today_str = datetime.now().strftime("%Y-%m-%d")
        store.record_transaction("pre-1", "#01", 2, 0, 2, 3.00, status="completed")
        store.close_day(today_str, counted_amount=3.00, note="")

        store.record_transaction("post-cancel", "#02", 1, 0, 1, 0.0, status="cancelled")
        store.record_transaction("post-err", "#03", 1, 0, 1, 0.0, status="error")
        store.record_transaction("post-ok", "#04", 1, 0, 1, 1.50, status="completed")

        status = store.get_closure_status(today_str)
        assert status["after_closure_jobs"] == 1

    def test_zero_trace_filename_never_persisted(self, tmp_path: Path) -> None:
        db_file = tmp_path / "zerotrace_fn.db"
        store = AccountingStore(db_path=db_file)
        try:
            store.record_transaction(
                job_id="zt-1",
                tag="#01",
                mono_sheets=1,
                color_sheets=0,
                total_sheets=1,
                price=1.50,
                filename="super_secret_patient_record.pdf",
            )
            assert store._records[-1].filename is None
            row = store._conn.execute(
                "SELECT filename FROM job_records WHERE job_id = ?", ("zt-1",)
            ).fetchone()
            assert row is not None
            assert row["filename"] is None
        finally:
            store.close()

    def test_close_day_rollback_on_sql_failure(self) -> None:
        store = AccountingStore()
        today_str = datetime.now().strftime("%Y-%m-%d")
        store.record_transaction("rb-1", "#01", 2, 0, 2, 3.00, status="completed")

        real_conn = store._conn

        class FailingUpdateConn:
            def __init__(self, inner: sqlite3.Connection) -> None:
                self._inner = inner

            def execute(self, sql: str, params: tuple = ()):
                if "UPDATE job_records" in sql:
                    raise sqlite3.OperationalError("simulated failure")
                return self._inner.execute(sql, params)

            def commit(self) -> None:
                self._inner.commit()

            def rollback(self) -> None:
                self._inner.rollback()

        store._conn = FailingUpdateConn(real_conn)  # type: ignore[assignment]
        try:
            with pytest.raises(sqlite3.OperationalError, match="simulated failure"):
                store.close_day(today_str, counted_amount=3.00, note="")
        finally:
            store._conn = real_conn

        # Closure insert must have been rolled back
        assert store.is_day_locked(today_str) is False
        assert (
            store._conn.execute("SELECT COUNT(*) FROM daily_closures").fetchone()[0]
            == 0
        )

    def test_migration_v3_lifts_unique_constraint_on_existing_db(
        self, tmp_path: Path
    ) -> None:
        db_file = tmp_path / "legacy_unique_closure.db"
        conn = sqlite3.connect(db_file)
        conn.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at REAL NOT NULL,
                down_sql TEXT NOT NULL
            );
            CREATE TABLE job_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT, tag TEXT, filename TEXT, pages INTEGER,
                mono_sheets INTEGER, color_sheets INTEGER, total_sheets INTEGER,
                duplex INTEGER, copies INTEGER, price REAL, payment_method TEXT,
                status TEXT NOT NULL DEFAULT 'completed',
                timestamp REAL, date_str TEXT, time_str TEXT, hour INTEGER,
                after_closure INTEGER NOT NULL DEFAULT 0, closure_id INTEGER,
                history_hidden INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE daily_closures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date_str TEXT UNIQUE NOT NULL,
                completed_jobs INTEGER, cancelled_jobs INTEGER, error_jobs INTEGER,
                mono_sheets INTEGER, color_sheets INTEGER,
                system_revenue REAL, counted_amount REAL, difference REAL,
                note TEXT, closed_at REAL, closed_at_str TEXT
            );
            INSERT INTO schema_migrations (version, name, applied_at, down_sql)
            VALUES (1, '001', 1.0, ''), (2, '002', 2.0, '');
            """
        )
        conn.commit()
        conn.close()

        store = AccountingStore(db_path=db_file)
        try:
            today_str = datetime.now().strftime("%Y-%m-%d")
            store.record_transaction("m-1", "#01", 2, 0, 2, 4.00, status="completed")
            store.close_day(today_str, counted_amount=4.00)
            store.record_transaction("m-2", "#02", 3, 0, 3, 6.00, status="completed")
            second = store.close_day(today_str, counted_amount=6.00)
            assert second["closure"]["system_revenue"] == 6.00
            assert store.get_closure_status(today_str)["closure_count"] == 2
        finally:
            store.close()

    def test_closing_yesterday_does_not_chain_older_days_or_reopen_closed_past_days(
        self, tmp_path: Path
    ) -> None:
        db_file = tmp_path / "past_chain.db"
        store = AccountingStore(db_path=db_file)
        try:
            today_str = datetime.now().strftime("%Y-%m-%d")
            yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
            three_days_ago_str = (datetime.now() - timedelta(days=3)).strftime(
                "%Y-%m-%d"
            )
            five_days_ago_str = (datetime.now() - timedelta(days=5)).strftime(
                "%Y-%m-%d"
            )

            for idx, d_str in enumerate(
                [five_days_ago_str, three_days_ago_str, yesterday_str]
            ):
                store._conn.execute(
                    """
                    INSERT INTO job_records (
                        job_id, tag, pages, mono_sheets, color_sheets, total_sheets,
                        price, payment_method, status, timestamp, date_str, time_str, hour
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"past-{idx}",
                        "#01",
                        2,
                        2,
                        0,
                        2,
                        5.00,
                        "cash",
                        "completed",
                        1700000000.0 + idx,
                        d_str,
                        "12:00:00",
                        12,
                    ),
                )
            store._conn.commit()
            store._load_records_from_db()

            # Before closing yesterday, only the most recent unclosed day (yesterday) is prompted
            assert (
                store.get_closure_status(today_str)["unclosed_previous_date"]
                == yesterday_str
            )

            # Once yesterday is closed, older days (3 days ago, 5 days ago) must NOT be prompted
            store.close_day(yesterday_str, counted_amount=5.00, note="")
            assert store.get_closure_status(today_str)["unclosed_previous_date"] is None
        finally:
            store.close()

        # Verify mock seeder does not leave past days unclosed
        from tools.seed_mock_jobs import seed_jobs

        seed_jobs(db_path=db_file, count=30, days=7, seed=42)
        store_after_seed = AccountingStore(db_path=db_file)
        try:
            assert (
                store_after_seed.get_closure_status(today_str)["unclosed_previous_date"]
                is None
            )
        finally:
            store_after_seed.close()

    def test_closing_today_does_not_lock_unclosed_previous_day(self) -> None:
        store = AccountingStore()
        try:
            today_str = datetime.now().strftime("%Y-%m-%d")
            yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

            # Insert an unclosed completed record for yesterday
            store._conn.execute(
                """
                INSERT INTO job_records (
                    job_id, tag, pages, mono_sheets, color_sheets, total_sheets,
                    price, payment_method, status, timestamp, date_str, time_str, hour
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "y-open-1",
                    "#01",
                    3,
                    3,
                    0,
                    3,
                    5.00,
                    "cash",
                    "completed",
                    1700000000.0,
                    yesterday_str,
                    "14:00:00",
                    14,
                ),
            )
            store._conn.commit()
            store._load_records_from_db()

            # Record a completed transaction for today
            store.record_transaction(
                job_id="t-open-1",
                tag="#02",
                mono_sheets=4,
                color_sheets=0,
                total_sheets=4,
                price=10.00,
                status="completed",
            )

            # Closing today must only summarize and lock today's records
            res = store.close_day(today_str, counted_amount=10.00, note="")
            assert res["closure"]["system_revenue"] == 10.00
            assert res["closure"]["completed_jobs"] == 1

            y_row = store._conn.execute(
                "SELECT closure_id FROM job_records WHERE job_id = ?", ("y-open-1",)
            ).fetchone()
            t_row = store._conn.execute(
                "SELECT closure_id FROM job_records WHERE job_id = ?", ("t-open-1",)
            ).fetchone()
            assert y_row["closure_id"] is None
            assert t_row["closure_id"] == res["closure"]["id"]

            by_id = {r.job_id: r for r in store._records}
            assert by_id["y-open-1"].closure_id is None
            assert by_id["t-open-1"].closure_id == res["closure"]["id"]

            assert store.is_day_locked(yesterday_str) is False
            assert store.is_day_locked(today_str) is True
            assert (
                store.get_closure_status(today_str)["unclosed_previous_date"]
                == yesterday_str
            )
        finally:
            store.close()
