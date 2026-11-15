"""
Tests for Phase 3 Accounting Summary Reports and Period CSV Export.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from unittest.mock import patch

from core.accounting import AccountingStore
from tests.test_server import make_test_environment


def _insert_job(
    store: AccountingStore,
    *,
    job_id: str,
    date_str: str,
    time_str: str = "10:00:00",
    hour: int = 10,
    price: float = 10.0,
    mono_sheets: int = 2,
    color_sheets: int = 1,
    pages: int = 3,
    status: str = "completed",
    tag: str = "#01",
    duplex: bool | None = False,
    copies: int | None = 1,
    printer_name: str | None = None,
) -> None:
    duplex_db = None if duplex is None else (1 if duplex else 0)
    store._conn.execute(
        """
        INSERT INTO job_records (
            job_id, tag, filename, pages, mono_sheets, color_sheets,
            total_sheets, duplex, copies, price, payment_method, status,
            timestamp, date_str, time_str, hour, after_closure, closure_id,
            printer_name
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            tag,
            "doc.pdf",
            pages,
            mono_sheets,
            color_sheets,
            mono_sheets + color_sheets,
            duplex_db,
            copies,
            price,
            "cash",
            status,
            1700000000.0,
            date_str,
            time_str,
            hour,
            0,
            None,
            printer_name,
        ),
    )
    store._conn.commit()


class _FixedDatetime:
    """Helper to freeze `datetime.now()` in core.accounting."""

    def __init__(self, fixed: datetime) -> None:
        self._fixed = fixed

    def now(self) -> datetime:
        return self._fixed

    def fromtimestamp(self, ts: float) -> datetime:
        return datetime.fromtimestamp(ts)


class TestSummaryReportPeriods:
    """Verify period range calculations, comparisons, charts, and closures."""

    def test_today_period_no_previous_data_has_no_comparison(self) -> None:
        store = AccountingStore()
        try:
            fixed_now = datetime(2026, 4, 15, 14, 30, 0)  # Wednesday
            _insert_job(
                store,
                job_id="t1",
                date_str="2026-04-15",
                hour=10,
                price=15.0,
                mono_sheets=3,
                color_sheets=1,
            )
            _insert_job(
                store,
                job_id="t2",
                date_str="2026-04-15",
                hour=14,
                price=25.0,
                mono_sheets=5,
                color_sheets=0,
            )
            _insert_job(
                store,
                job_id="t-cancelled",
                date_str="2026-04-15",
                hour=14,
                price=50.0,
                status="cancelled",
            )

            with patch("core.accounting.datetime", _FixedDatetime(fixed_now)):
                report = store.get_summary_report(period="today")

            assert report["period"] == "today"
            assert report["start_date"] == "2026-04-15"
            assert report["end_date"] == "2026-04-15"
            assert report["previous_start_date"] == "2026-04-14"
            assert report["previous_end_date"] == "2026-04-14"
            assert report["comparison_label"] == "Düne göre"
            assert report["has_comparison"] is False
            assert report["revenue_change_pct"] is None
            assert report["jobs_change_pct"] is None
            assert report["avg_change_pct"] is None

            assert report["revenue"] == 40.0
            assert report["job_count"] == 2
            assert report["mono_sheets"] == 8
            assert report["color_sheets"] == 1
            assert report["avg_ticket"] == 20.0
            assert len(report["daily_revenue"]) == 1
            assert report["daily_revenue"][0] == {
                "date": "2026-04-15",
                "label": "Çar",
                "revenue": 40.0,
            }
        finally:
            store.close()

    def test_week_period_with_increase_and_decrease_comparison(self) -> None:
        store = AccountingStore()
        try:
            # 2026-04-15 is Wednesday -> week is 2026-04-13..2026-04-19
            # previous week is 2026-04-06..2026-04-12
            fixed_now = datetime(2026, 4, 15, 11, 0, 0)

            # Previous week: 2 jobs, total revenue 100.0, avg 50.0
            _insert_job(store, job_id="p1", date_str="2026-04-06", price=40.0)
            _insert_job(store, job_id="p2", date_str="2026-04-10", price=60.0)

            # Current week: 3 jobs, total revenue 75.0, avg 25.0
            # revenue: -25%, jobs: +50%, avg: -50%
            _insert_job(store, job_id="c1", date_str="2026-04-13", price=25.0)
            _insert_job(store, job_id="c2", date_str="2026-04-15", price=25.0)
            _insert_job(store, job_id="c3", date_str="2026-04-15", price=25.0)

            with patch("core.accounting.datetime", _FixedDatetime(fixed_now)):
                report = store.get_summary_report(period="week")

            assert report["period"] == "week"
            assert report["start_date"] == "2026-04-13"
            assert report["end_date"] == "2026-04-19"
            assert report["previous_start_date"] == "2026-04-06"
            assert report["previous_end_date"] == "2026-04-12"
            assert report["comparison_label"] == "Geçen haftaya göre"
            assert report["has_comparison"] is True
            assert report["revenue"] == 75.0
            assert report["job_count"] == 3
            assert report["avg_ticket"] == 25.0
            assert report["revenue_change_pct"] == -25
            assert report["jobs_change_pct"] == 50
            assert report["avg_change_pct"] == -50

            assert len(report["daily_revenue"]) == 7
            assert [d["label"] for d in report["daily_revenue"]] == [
                "Pzt",
                "Sal",
                "Çar",
                "Per",
                "Cum",
                "Cmt",
                "Paz",
            ]
            assert report["daily_revenue"][0]["revenue"] == 25.0
            assert report["daily_revenue"][2]["revenue"] == 50.0
        finally:
            store.close()

    def test_month_period_and_year_boundary(self) -> None:
        store = AccountingStore()
        try:
            fixed_now = datetime(2026, 1, 20, 9, 0, 0)
            _insert_job(store, job_id="dec1", date_str="2025-12-15", price=50.0)
            _insert_job(store, job_id="jan1", date_str="2026-01-05", price=100.0)

            with patch("core.accounting.datetime", _FixedDatetime(fixed_now)):
                report = store.get_summary_report(period="month")

            assert report["period"] == "month"
            assert report["start_date"] == "2026-01-01"
            assert report["end_date"] == "2026-01-31"
            assert report["previous_start_date"] == "2025-12-01"
            assert report["previous_end_date"] == "2025-12-31"
            assert report["comparison_label"] == "Geçen aya göre"
            assert report["has_comparison"] is True
            assert report["revenue_change_pct"] == 100
            assert len(report["daily_revenue"]) == 31
        finally:
            store.close()

    def test_custom_period_equal_length_previous_range(self) -> None:
        store = AccountingStore()
        try:
            # Custom 3-day range: 2026-04-10..2026-04-12 -> prev: 2026-04-07..2026-04-09
            _insert_job(store, job_id="prev", date_str="2026-04-08", price=20.0)
            _insert_job(store, job_id="curr", date_str="2026-04-11", price=30.0)

            report = store.get_summary_report(
                period="custom",
                start_date="2026-04-10",
                end_date="2026-04-12",
            )
            assert report["period"] == "custom"
            assert report["start_date"] == "2026-04-10"
            assert report["end_date"] == "2026-04-12"
            assert report["previous_start_date"] == "2026-04-07"
            assert report["previous_end_date"] == "2026-04-09"
            assert report["comparison_label"] == "Önceki döneme göre"
            assert report["has_comparison"] is True
            assert report["revenue_change_pct"] == 50
            assert len(report["daily_revenue"]) == 3
        finally:
            store.close()

    def test_hourly_density_and_closures_list(self) -> None:
        store = AccountingStore()
        try:
            _insert_job(store, job_id="h1", date_str="2026-04-10", hour=9, price=10.0)
            _insert_job(store, job_id="h2", date_str="2026-04-10", hour=9, price=10.0)
            _insert_job(store, job_id="h3", date_str="2026-04-11", hour=22, price=10.0)

            store.close_day(date_str="2026-04-10", counted_amount=20.0)
            store.close_day(
                date_str="2026-04-11", counted_amount=15.0, note="Kasa fazlası"
            )

            report = store.get_summary_report(
                period="custom",
                start_date="2026-04-10",
                end_date="2026-04-11",
            )
            hours = {item["hour"]: item for item in report["hourly_density"]}
            # 08..20 base + active hour 22
            for h in range(8, 21):
                assert h in hours
            assert hours[9] == {"hour": 9, "label": "09:00", "jobs": 2}
            assert hours[22] == {"hour": 22, "label": "22:00", "jobs": 1}

            # Closures ordered date_str DESC
            assert [c["date_str"] for c in report["closures"]] == [
                "2026-04-11",
                "2026-04-10",
            ]
            assert report["closures"][0]["difference"] == 5.0
            assert report["closures"][0]["note"] == "Kasa fazlası"
        finally:
            store.close()


class TestSummaryCsvExportAndEndpoints:
    """Verify UTF-8 BOM CSV export and FastAPI summary endpoints."""

    def test_export_period_csv_closures_and_jobs_with_utf8_bom(self) -> None:
        store = AccountingStore()
        try:
            _insert_job(
                store,
                job_id="j1",
                date_str="2026-04-10",
                time_str="10:15:00",
                tag="=SUM(A1)",
                pages=4,
                mono_sheets=2,
                color_sheets=0,
                duplex=True,
                copies=2,
                price=12.5,
                printer_name="Epson L3250",
            )
            store.close_day(
                date_str="2026-04-10",
                counted_amount=10.0,
                note="+eksik sayım",
            )

            closures_bytes = store.export_period_csv(
                period="custom",
                start_date="2026-04-10",
                end_date="2026-04-10",
                scope="closures",
            )
            assert closures_bytes.startswith(b"\xef\xbb\xbf")
            closures_text = closures_bytes.decode("utf-8-sig")
            assert ";" in closures_text.splitlines()[0]
            rows = list(csv.reader(io.StringIO(closures_text), delimiter=";"))
            assert rows[0] == [
                "Tarih",
                "Tamamlanan İş",
                "İptal İş",
                "S/B Sayfa",
                "Renkli Sayfa",
                "Sistem Cirosu",
                "Sayılan Tutar",
                "Kasa Farkı",
                "Fark Notu",
                "Kapanış Saati",
            ]
            assert rows[1][0] == "2026-04-10"
            assert rows[1][5] == "12.50"
            assert rows[1][6] == "10.00"
            assert rows[1][7] == "-2.50"
            assert rows[1][8] == "'+eksik sayım"
            assert "T" not in rows[1][9]

            jobs_bytes = store.export_period_csv(
                period="custom",
                start_date="2026-04-10",
                end_date="2026-04-10",
                scope="jobs",
            )
            assert jobs_bytes.startswith(b"\xef\xbb\xbf")
            jobs_text = jobs_bytes.decode("utf-8-sig")
            assert ";" in jobs_text.splitlines()[0]
            job_rows = list(csv.reader(io.StringIO(jobs_text), delimiter=";"))
            assert job_rows[0] == [
                "Tarih",
                "Saat",
                "Etiket",
                "Durum",
                "Sayfa",
                "S/B Yaprak",
                "Renkli Yaprak",
                "Çift Yüz",
                "Kopya",
                "Tutar",
                "Yazıcı",
            ]
            assert job_rows[1][2] == "'=SUM(A1)"
            assert job_rows[1][7] == "Evet"
            assert job_rows[1][9] == "12.50"
            assert job_rows[1][10] == "Epson L3250"
        finally:
            store.close()

    def test_summary_and_export_api_endpoints(self) -> None:
        client, state, _ = make_test_environment()
        today_str = datetime.now().strftime("%Y-%m-%d")
        _insert_job(
            state.accounting,
            job_id="api-1",
            date_str=today_str,
            price=18.0,
            mono_sheets=6,
            color_sheets=0,
            printer_name="HP LaserJet",
        )

        res = client.get("/api/kiosk/accounting/summary?period=week")
        assert res.status_code == 200
        data = res.json()
        assert data["period"] == "week"
        assert data["revenue"] == 18.0
        assert data["job_count"] == 1
        assert data["printer_breakdown"] == [{"printer_name": "HP LaserJet", "jobs": 1}]
        assert len(data["daily_revenue"]) == 7

        bad_res = client.get("/api/kiosk/accounting/summary?period=invalid")
        assert bad_res.status_code == 400

        export_res = client.get(
            "/api/kiosk/accounting/summary/export?period=week&scope=jobs"
        )
        assert export_res.status_code == 200
        assert export_res.headers["content-type"].startswith("text/csv")
        assert "attachment;" in export_res.headers["content-disposition"]
        assert export_res.content.startswith(b"\xef\xbb\xbf")
        exported_rows = list(
            csv.reader(
                io.StringIO(export_res.content.decode("utf-8-sig")),
                delimiter=";",
            )
        )
        assert len(exported_rows) == 2
        assert len(exported_rows[0]) == 11
        assert exported_rows[1][10] == "HP LaserJet"
