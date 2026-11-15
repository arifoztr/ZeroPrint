"""
ZeroPrint Tests for Ephemeral RAM-Only Accounting & End-of-Day Z-Report.

Verifies:
- AccountingStore singleton and thread safety
- Zero-Trace privacy compliance (no filenames, IPs, or payload bytes)
- Daily Z-Report generation, 24h hourly distribution, and thermal receipt formatting
- CSV export and date filtering
- Integration with print spooling and Kiosk Accounting REST endpoints
"""

from __future__ import annotations

import concurrent.futures
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from core.accounting import AccountingStore, get_accounting_store
from server.state import AppState
from tests.test_server import make_test_environment, solve_pow


class TestAccountingStoreCore:
    """Unit tests for AccountingStore ledger operations."""

    def test_singleton_accessor(self) -> None:
        store1 = get_accounting_store()
        store2 = get_accounting_store()
        assert store1 is store2

    def test_record_transaction_and_zero_trace(self) -> None:
        store = AccountingStore()
        rec = store.record_transaction(
            job_id="job-1234",
            tag="#01",
            mono_sheets=4,
            color_sheets=1,
            total_sheets=5,
            price=11.00,
            payment_method="cash",
            pages=5,
        )

        assert rec["job_id"] == "job-1234"
        assert rec["tag"] == "#01"
        assert rec["mono_sheets"] == 4
        assert rec["color_sheets"] == 1
        assert rec["total_sheets"] == 5
        assert rec["price"] == 11.00
        assert rec["payment_method"] == "cash"
        assert rec["pages"] == 5

        # Verify Zero-Trace compliance: NO user data, payload bytes, or filename stored
        internal_rec = store._records[0]
        assert internal_rec.filename is None
        assert not hasattr(internal_rec, "client_ip")
        assert not hasattr(internal_rec, "payload")
        assert not hasattr(internal_rec, "data")

    def test_daily_report_empty(self) -> None:
        store = AccountingStore()
        report = store.get_daily_report("2026-11-08")

        assert report["date"] == "2026-11-08"
        assert report["total_jobs"] == 0
        assert report["total_sheets"] == 0
        assert report["mono_sheets"] == 0
        assert report["color_sheets"] == 0
        assert report["mono_percent"] == 0.0
        assert report["color_percent"] == 0.0
        assert report["total_revenue"] == 0.0
        assert len(report["hourly_distribution"]) == 24
        assert "ZEROPRINT KIOSK" in report["receipt_text"]
        assert "GÜN SONU Z-RAPORU" in report["receipt_text"]

    def test_daily_report_with_metrics(self) -> None:
        store = AccountingStore()
        store.record_transaction(
            job_id="j1",
            tag="#01",
            mono_sheets=3,
            color_sheets=1,
            total_sheets=4,
            price=9.50,
            payment_method="cash",
            pages=4,
        )
        store.record_transaction(
            job_id="j2",
            tag="#02",
            mono_sheets=5,
            color_sheets=0,
            total_sheets=5,
            price=7.50,
            payment_method="card",
            pages=5,
        )

        report = store.get_daily_report()
        assert report["total_jobs"] == 2
        assert report["total_sheets"] == 9
        assert report["mono_sheets"] == 8
        assert report["color_sheets"] == 1
        assert report["mono_percent"] == 88.9
        assert report["color_percent"] == 11.1
        assert report["total_revenue"] == 17.00
        assert report["payment_methods"]["cash"] == 9.50
        assert report["payment_methods"]["card"] == 7.50

        # Receipt text check
        receipt = report["receipt_text"]
        assert "Toplam İş Sayısı      : 2" in receipt
        assert "Toplam Basılan Yaprak : 9 sf" in receipt
        assert "17.00 TL" in receipt
        assert "[GÜVENLİ VE SIFIR-İZLİ BASKI SİSTEMİ]" in receipt

    def test_export_csv(self) -> None:
        store = AccountingStore()
        store.record_transaction(
            job_id="j-csv",
            tag="#07",
            mono_sheets=2,
            color_sheets=0,
            total_sheets=2,
            price=3.00,
            payment_method="cash",
            pages=2,
            printer_name="HP LaserJet",
        )

        csv_text = store.export_csv()
        lines = [line.strip() for line in csv_text.strip().split("\n") if line.strip()]
        assert len(lines) == 2  # Header + 1 record
        header = lines[0].split(",")
        assert header == [
            "timestamp",
            "date",
            "time",
            "job_id",
            "tag",
            "mono_sheets",
            "color_sheets",
            "total_sheets",
            "price",
            "payment_method",
            "pages",
            "printer_name",
        ]
        row = lines[1].split(",")
        assert row[3] == "j-csv"
        assert row[4] == "#07"
        assert row[5] == "2"
        assert row[6] == "0"
        assert row[7] == "2"
        assert row[8] == "3.00"
        assert row[9] == "cash"
        assert row[10] == "2"
        assert row[11] == "HP LaserJet"

    def test_reset_daily_ledger(self) -> None:
        store = AccountingStore()
        store.record_transaction("j-1", "#01", 1, 0, 1, 1.50)
        assert len(store._records) == 1
        store.reset_daily_ledger()
        assert len(store._records) == 0

    def test_concurrent_recording_thread_safety(self) -> None:
        store = AccountingStore()
        thread_count = 10
        ops_per_thread = 20

        def worker(thread_idx: int) -> None:
            for i in range(ops_per_thread):
                store.record_transaction(
                    job_id=f"t{thread_idx}-{i}",
                    tag=f"#{i:02d}",
                    mono_sheets=1,
                    color_sheets=1,
                    total_sheets=2,
                    price=6.50,
                    payment_method="cash",
                    pages=2,
                )

        with concurrent.futures.ThreadPoolExecutor(
            max_workers=thread_count
        ) as executor:
            futures = [executor.submit(worker, idx) for idx in range(thread_count)]
            concurrent.futures.wait(futures)

        report = store.get_daily_report()
        expected_jobs = thread_count * ops_per_thread
        assert report["total_jobs"] == expected_jobs
        assert report["total_sheets"] == expected_jobs * 2
        assert report["mono_sheets"] == expected_jobs
        assert report["color_sheets"] == expected_jobs
        assert report["total_revenue"] == round(expected_jobs * 6.50, 2)


class TestAccountingApiIntegration:
    """Tests /api/kiosk/accounting REST endpoints and printing integration."""

    @pytest.fixture
    def test_app(self) -> tuple[TestClient, AppState]:
        client, state, _ = make_test_environment()
        state.accounting.reset_daily_ledger()
        return client, state

    def test_get_accounting_report_endpoint(
        self, test_app: tuple[TestClient, AppState]
    ) -> None:
        client, state = test_app
        state.accounting.record_transaction(
            job_id="api-job",
            tag="#01",
            mono_sheets=3,
            color_sheets=2,
            total_sheets=5,
            price=14.50,
            payment_method="cash",
            pages=5,
        )

        res = client.get("/api/kiosk/accounting/report")
        assert res.status_code == 200
        data = res.json()
        assert data["total_jobs"] == 1
        assert data["total_sheets"] == 5
        assert data["total_revenue"] == 14.50
        assert len(data["hourly_distribution"]) == 24
        assert "receipt_text" in data

    def test_get_accounting_export_endpoint(
        self, test_app: tuple[TestClient, AppState]
    ) -> None:
        client, state = test_app
        state.accounting.record_transaction(
            job_id="api-exp",
            tag="#02",
            mono_sheets=1,
            color_sheets=0,
            total_sheets=1,
            price=1.50,
            payment_method="card",
            pages=1,
        )

        res = client.get("/api/kiosk/accounting/export?format=csv")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/csv")
        assert "attachment; filename=" in res.headers["content-disposition"]
        assert res.content.startswith(b"\xef\xbb\xbf")
        assert "api-exp" in res.text

        # Invalid format
        bad_res = client.get("/api/kiosk/accounting/export?format=json")
        assert bad_res.status_code == 400
        assert "Unsupported export format" in bad_res.json()["detail"]

    def test_print_job_records_transaction_in_accounting(
        self, test_app: tuple[TestClient, AppState]
    ) -> None:
        client, state = test_app
        token = state.qr_manager.current_token()
        ch = state.pow_manager.generate_challenge()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        # Upload a 1-page sample document
        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \ntrailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n188\n%%EOF"

        up_res = client.post(
            "/api/upload",
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": str(nonce),
                "copies": "2",
                "color": "false",
            },
            files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
        )
        assert up_res.status_code == 200, up_res.text
        job_id = up_res.json()["job_id"]

        # Call POST /api/kiosk/jobs/{job_id}/print with custom price and payment method
        print_res = client.post(
            f"/api/kiosk/jobs/{job_id}/print",
            json={"printer": "DeskJet", "price": 5.00, "payment_method": "pos_card"},
        )
        assert print_res.status_code == 200, print_res.text
        assert print_res.json()["status"] == "printed"

        # Verify transaction was recorded in AccountingStore!
        report = state.accounting.get_daily_report()
        assert report["total_jobs"] == 1
        assert report["total_sheets"] == 2  # 1 page x 2 copies
        assert report["total_revenue"] == 5.00
        assert report["payment_methods"]["pos_card"] == 5.00
        assert report["printer_breakdown"] == {"DeskJet": 1}

        hist_res = client.get("/api/kiosk/history")
        assert hist_res.status_code == 200
        hist = hist_res.json()
        assert len(hist) == 1
        assert hist[0]["job_id"] == job_id
        assert hist[0]["printer_name"] == "DeskJet"


class TestAccountingAuditorEdgeCases:
    """Rigorous QA Auditor Edge Case & Boundary Verification for Accounting & Z-Report."""

    def test_zero_jobs_metrics_and_zero_division_safety(self) -> None:
        store = AccountingStore()
        report = store.get_daily_report()

        assert report["total_jobs"] == 0
        assert report["total_sheets"] == 0
        assert report["mono_sheets"] == 0
        assert report["color_sheets"] == 0
        assert report["mono_percent"] == 0.0
        assert report["color_percent"] == 0.0
        assert report["mono_ratio"] == 0.0
        assert report["color_ratio"] == 0.0
        assert report["total_revenue"] == 0.0
        assert isinstance(report["receipt_text"], str)
        assert "Toplam Basılan Yaprak : 0 sf" in report["receipt_text"]
        assert "TOPLAM CİRO             : 0.00 TL" in report["receipt_text"]

    def test_negative_nan_inf_and_excessive_prices(self) -> None:
        store = AccountingStore()

        # Negative price clamped to 0.0
        r_neg = store.record_transaction("j-neg", "#01", 1, 0, 1, -15.50)
        assert r_neg["price"] == 0.0

        # Zero price
        r_zero = store.record_transaction("j-zero", "#02", 2, 0, 2, 0.0)
        assert r_zero["price"] == 0.0

        # float NaN and Inf
        r_nan = store.record_transaction("j-nan", "#03", 1, 0, 1, float("nan"))
        assert r_nan["price"] == 0.0

        r_inf = store.record_transaction("j-inf", "#04", 1, 0, 1, float("inf"))
        assert r_inf["price"] == 0.0

        # Negative sheets clamped to 0
        r_sheets = store.record_transaction("j-sh", "#05", -5, -3, -8, 10.0)
        assert r_sheets["mono_sheets"] == 0
        assert r_sheets["color_sheets"] == 0
        assert r_sheets["total_sheets"] == 0

        # Very high realistic amount
        r_high = store.record_transaction("j-high", "#06", 100, 100, 200, 99999.95)
        assert r_high["price"] == 99999.95

    def test_date_filtering_past_future_and_whitespace(self) -> None:
        store = AccountingStore()
        store.record_transaction("j-today", "#01", 2, 1, 3, 7.50)

        # Future date has 0 records
        rep_future = store.get_daily_report("2099-12-31")
        assert rep_future["total_jobs"] == 0
        assert rep_future["total_revenue"] == 0.0

        # Past date has 0 records
        rep_past = store.get_daily_report("1970-01-01")
        assert rep_past["total_jobs"] == 0

        # CSV export with future date returns header only
        csv_future = store.export_csv("2099-12-31")
        lines = [ln for ln in csv_future.strip().split("\n") if ln.strip()]
        assert len(lines) == 1  # Header only

        # Leading / trailing whitespace in date query
        today_str = datetime.now().strftime("%Y-%m-%d")
        rep_ws = store.get_daily_report(f"  {today_str}  ")
        assert rep_ws["total_jobs"] == 1
        assert rep_ws["total_revenue"] == 7.50

    def test_csv_injection_and_formula_neutralization(self) -> None:
        store = AccountingStore()
        # Formulas that would trigger DDE/command execution in Excel/Calc
        store.record_transaction(
            job_id="=cmd|'/C calc'!A0",
            tag="@SUM(1,2)",
            mono_sheets=1,
            color_sheets=0,
            total_sheets=1,
            price=2.50,
            payment_method="+evil_method",
            pages=1,
        )
        # Tag with quotes and commas
        store.record_transaction(
            job_id="j-special",
            tag='Tag,"Special",Escaped',
            mono_sheets=2,
            color_sheets=0,
            total_sheets=2,
            price=3.00,
            payment_method="cash",
            pages=2,
        )

        csv_content = store.export_csv()
        lines = csv_content.splitlines()

        # Row 1 (formula injection attempt)
        row1 = lines[1]
        assert "'=cmd|'/C calc'!A0" in row1
        assert "'@SUM(1,2)" in row1
        assert "'+evil_method" in row1

        # Row 2 (quotes and commas properly escaped by csv standard)
        row2 = lines[2]
        assert '"Tag,""Special"",Escaped"' in row2

    def test_concurrent_100_jobs_thread_safety(self) -> None:
        store = AccountingStore()
        worker_count = 100

        def worker(idx: int) -> None:
            store.record_transaction(
                job_id=f"concurrent-{idx}",
                tag=f"#{idx:03d}",
                mono_sheets=2,
                color_sheets=1,
                total_sheets=3,
                price=8.00,
                payment_method="cash" if idx % 2 == 0 else "pos_card",
                pages=3,
            )
            # Concurrently read while other threads write
            if idx % 10 == 0:
                _ = store.get_daily_report()
                _ = store.export_csv()

        with concurrent.futures.ThreadPoolExecutor(max_workers=50) as executor:
            futures = [executor.submit(worker, i) for i in range(worker_count)]
            concurrent.futures.wait(futures)

        report = store.get_daily_report()
        assert report["total_jobs"] == 100
        assert report["total_sheets"] == 300
        assert report["mono_sheets"] == 200
        assert report["color_sheets"] == 100
        assert report["total_revenue"] == 800.00
        assert report["payment_methods"]["cash"] == 400.00
        assert report["payment_methods"]["pos_card"] == 400.00

    def test_get_history_ordering_and_color_labels(self) -> None:
        store = AccountingStore()
        # 1. Mono job
        store.record_transaction(
            job_id="j1",
            tag="#01",
            mono_sheets=2,
            color_sheets=0,
            total_sheets=2,
            price=3.00,
            payment_method="cash",
            pages=2,
        )
        # 2. Color job
        store.record_transaction(
            job_id="j2",
            tag="#02",
            mono_sheets=0,
            color_sheets=1,
            total_sheets=1,
            price=5.00,
            payment_method="pos_card",
            pages=1,
        )
        # 3. Mixed job
        store.record_transaction(
            job_id="j3",
            tag="#03",
            mono_sheets=3,
            color_sheets=2,
            total_sheets=5,
            price=14.50,
            payment_method="cash",
            pages=5,
        )

        history = store.get_history(limit=10)
        assert len(history) == 3
        # Newest first
        assert history[0]["tag"] == "#03"
        assert history[0]["color_label"] == "Renkli + S/B"
        assert history[0]["is_color"] is True
        assert history[0]["price"] == 14.50

        assert history[1]["tag"] == "#02"
        assert history[1]["color_label"] == "Renkli"
        assert history[1]["is_color"] is True
        assert history[1]["price"] == 5.00

        assert history[2]["tag"] == "#01"
        assert history[2]["color_label"] == "Siyah-Beyaz"
        assert history[2]["is_color"] is False
        assert history[2]["price"] == 3.00

    def test_kiosk_history_api_endpoint(self) -> None:
        client, state, _ = make_test_environment()

        state.accounting.record_transaction(
            job_id="j-api",
            tag="#99",
            mono_sheets=1,
            color_sheets=0,
            total_sheets=1,
            price=1.50,
            payment_method="cash",
            pages=1,
        )

        res = client.get("/api/kiosk/history")
        assert res.status_code == 200
        data = res.json()
        assert isinstance(data, list)
        assert len(data) >= 1
        assert data[0]["tag"] == "#99"
        assert data[0]["price"] == 1.50
        assert data[0]["color_label"] == "Siyah-Beyaz"
        assert data[0]["printer_name"] is None


class TestPrinterNameTracking:
    """Verify printer_name migration, Zero-Trace compliance, and API/batch/bundle flows."""

    def test_migration_003_adds_printer_name_on_existing_v2_db(self, tmp_path) -> None:
        import sqlite3
        import time

        db_file = tmp_path / "legacy_v2.db"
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
                job_id TEXT,
                tag TEXT,
                filename TEXT,
                pages INTEGER,
                mono_sheets INTEGER,
                color_sheets INTEGER,
                total_sheets INTEGER,
                duplex INTEGER,
                copies INTEGER,
                price REAL,
                payment_method TEXT,
                status TEXT NOT NULL DEFAULT 'completed',
                timestamp REAL,
                date_str TEXT,
                time_str TEXT,
                hour INTEGER,
                after_closure INTEGER NOT NULL DEFAULT 0,
                closure_id INTEGER,
                history_hidden INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE daily_closures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date_str TEXT UNIQUE NOT NULL,
                completed_jobs INTEGER,
                cancelled_jobs INTEGER,
                error_jobs INTEGER,
                mono_sheets INTEGER,
                color_sheets INTEGER,
                system_revenue REAL,
                counted_amount REAL,
                difference REAL,
                note TEXT,
                closed_at REAL,
                closed_at_str TEXT
            );
            INSERT INTO job_records (
                job_id, tag, filename, pages, mono_sheets, color_sheets,
                total_sheets, duplex, copies, price, payment_method, status,
                timestamp, date_str, time_str, hour, after_closure, closure_id,
                history_hidden
            ) VALUES (
                'old-1', '#01', NULL, 2, 2, 0, 2, 0, 1, 3.0, 'cash', 'completed',
                1700000000.0, '2026-01-01', '10:00:00', 10, 0, NULL, 0
            );
            """
        )
        conn.execute(
            "INSERT INTO schema_migrations VALUES (1, '001_initial_accounting_tables', ?, '')",
            (time.time(),),
        )
        conn.execute(
            "INSERT INTO schema_migrations VALUES (2, '002_add_history_hidden', ?, '')",
            (time.time(),),
        )
        conn.commit()
        conn.close()

        store = AccountingStore(db_path=db_file)
        try:
            mig_row = store._conn.execute(
                "SELECT name FROM schema_migrations WHERE version = 4"
            ).fetchone()
            assert mig_row is not None
            assert mig_row["name"] == "004_add_printer_name"

            # Legacy row remains readable with printer_name=None
            hist = store.get_history()
            assert len(hist) == 1
            assert hist[0]["job_id"] == "old-1"
            assert hist[0]["printer_name"] is None

            # New row persists printer_name and preserves Zero-Trace (filename=None)
            rec = store.record_transaction(
                job_id="new-2",
                tag="#02",
                mono_sheets=1,
                color_sheets=0,
                total_sheets=1,
                price=1.5,
                pages=1,
                printer_name="  Canon Pixma  ",
            )
            assert rec["printer_name"] == "Canon Pixma"
            row = store._conn.execute(
                "SELECT filename, printer_name FROM job_records WHERE job_id = 'new-2'"
            ).fetchone()
            assert row["filename"] is None
            assert row["printer_name"] == "Canon Pixma"

            # Rollback migration 3 works cleanly
            assert store.rollback_migration(4) is True
            cols = {
                r["name"]
                for r in store._conn.execute(
                    "PRAGMA table_info(job_records)"
                ).fetchall()
            }
            assert "printer_name" not in cols
        finally:
            store.close()

    def test_auto_printer_and_batch_bundle_record_actual_printer(self) -> None:
        client, state, _ = make_test_environment()
        state.accounting.reset_daily_ledger()
        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \ntrailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n188\n%%EOF"

        def _upload_one(bundle_id: str | None = None) -> str:
            token = state.qr_manager.current_token()
            ch = state.pow_manager.generate_challenge()
            nonce = solve_pow(ch["challenge"], ch["difficulty"])
            data = {
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": str(nonce),
                "copies": "1",
                "color": "false",
            }
            if bundle_id:
                data["bundle_id"] = bundle_id
            res = client.post(
                "/api/upload",
                data=data,
                files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
            )
            assert res.status_code == 200, res.text
            return res.json()["job_id"]

        # 1. Batch print with explicit printer
        j_batch = _upload_one()
        b_res = client.post(
            "/api/kiosk/jobs/print-batch",
            json={"job_ids": [j_batch], "printer": "LaserJet_Pro"},
        )
        assert b_res.status_code == 200, b_res.text

        # 2. Bundle print with auto routing (mocked spooler default is Test_Printer)
        j_bundle = _upload_one(bundle_id="bnd-printer-1")
        bnd_res = client.post(
            "/api/bundles/bnd-printer-1/print",
            json={"printer": "auto", "payment_method": "cash"},
        )
        assert bnd_res.status_code == 200, bnd_res.text
        actual_bundle_printer = bnd_res.json()["results"][0]["printer"]
        assert actual_bundle_printer != "auto"

        hist = client.get("/api/kiosk/history").json()
        by_id = {item["job_id"]: item for item in hist}
        assert by_id[j_batch]["printer_name"] == "LaserJet_Pro"
        assert by_id[j_bundle]["printer_name"] == actual_bundle_printer
