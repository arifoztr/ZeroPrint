"""
ZeroPrint SQLite-Backed Accounting, End-of-Day Z-Report & Daily Closure Engine.

Maintains operational metrics for POS cash tracking, daily auditing,
end-of-day closures, and thermal receipt generation.
"""

from __future__ import annotations

import calendar
import csv
import io
import math
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any


def _sanitize_csv_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula injection by prefixing risky leading characters with a single quote."""
    if (
        isinstance(value, str)
        and value
        and value[0] in ("=", "+", "-", "@", "\t", "\r")
    ):
        return f"'{value}"
    return value


@dataclass
class TransactionRecord:
    """Transaction record for print accounting."""

    job_id: str
    tag: str
    mono_sheets: int
    color_sheets: int
    total_sheets: int
    price: float
    payment_method: str
    pages: int
    timestamp: float
    date_str: str
    time_str: str
    hour: int
    duplex: bool | None = None
    copies: int | None = None
    status: str = "completed"
    filename: str | None = None
    after_closure: bool = False
    closure_id: int | None = None
    history_hidden: bool = False
    printer_name: str | None = None


_MIGRATIONS: list[tuple[int, str, str, str]] = [
    (
        1,
        "001_initial_accounting_tables",
        """
        CREATE TABLE IF NOT EXISTS job_records (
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
            closure_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_job_records_date ON job_records(date_str);
        CREATE INDEX IF NOT EXISTS idx_job_records_closure ON job_records(closure_id);
        CREATE TABLE IF NOT EXISTS daily_closures (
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
        """,
        """
        DROP TABLE IF EXISTS daily_closures;
        DROP TABLE IF EXISTS job_records;
        """,
    ),
    (
        2,
        "002_add_history_hidden",
        """
        ALTER TABLE job_records ADD COLUMN history_hidden INTEGER NOT NULL DEFAULT 0;
        CREATE INDEX IF NOT EXISTS idx_job_records_history_hidden ON job_records(history_hidden);
        """,
        """
        DROP INDEX IF EXISTS idx_job_records_history_hidden;
        ALTER TABLE job_records DROP COLUMN history_hidden;
        """,
    ),
    (
        3,
        "003_allow_multiple_daily_closures",
        """
        CREATE TABLE daily_closures_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date_str TEXT NOT NULL,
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
        INSERT INTO daily_closures_new (
            id, date_str, completed_jobs, cancelled_jobs, error_jobs,
            mono_sheets, color_sheets, system_revenue, counted_amount,
            difference, note, closed_at, closed_at_str
        )
        SELECT
            id, date_str, completed_jobs, cancelled_jobs, error_jobs,
            mono_sheets, color_sheets, system_revenue, counted_amount,
            difference, note, closed_at, closed_at_str
        FROM daily_closures;
        DROP TABLE daily_closures;
        ALTER TABLE daily_closures_new RENAME TO daily_closures;
        CREATE INDEX IF NOT EXISTS idx_daily_closures_date ON daily_closures(date_str);
        """,
        """
        DROP INDEX IF EXISTS idx_daily_closures_date;
        CREATE TABLE daily_closures_old (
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
        INSERT INTO daily_closures_old (
            id, date_str, completed_jobs, cancelled_jobs, error_jobs,
            mono_sheets, color_sheets, system_revenue, counted_amount,
            difference, note, closed_at, closed_at_str
        )
        SELECT
            id, date_str, completed_jobs, cancelled_jobs, error_jobs,
            mono_sheets, color_sheets, system_revenue, counted_amount,
            difference, note, closed_at, closed_at_str
        FROM daily_closures
        WHERE id IN (SELECT MAX(id) FROM daily_closures GROUP BY date_str);
        DROP TABLE daily_closures;
        ALTER TABLE daily_closures_old RENAME TO daily_closures;
        """,
    ),
    (
        4,
        "004_add_printer_name",
        """
        ALTER TABLE job_records ADD COLUMN printer_name TEXT;
        """,
        """
        ALTER TABLE job_records DROP COLUMN printer_name;
        """,
    ),
]


class AccountingStore:
    """
    Thread-safe SQLite-backed accounting ledger for kiosk operations,
    Z-Reports, and end-of-day closures.
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        if db_path is None:
            self._db_path = ":memory:"
        else:
            path_obj = Path(db_path)
            path_obj.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = str(path_obj)

        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._records: list[TransactionRecord] = []

        self._run_migrations()
        self._load_records_from_db()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def _backup_file_db(self) -> None:
        """Create a `<db>.bak` backup before applying migrations on a file-based DB."""
        if self._db_path == ":memory:":
            return
        db_file = Path(self._db_path)
        if not db_file.exists() or db_file.stat().st_size == 0:
            return
        bak_path = f"{self._db_path}.bak"
        bak_conn = sqlite3.connect(bak_path)
        try:
            self._conn.backup(bak_conn)
        finally:
            bak_conn.close()

    def _run_migrations(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at REAL NOT NULL,
                    down_sql TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

            applied = {
                row["version"]
                for row in self._conn.execute(
                    "SELECT version FROM schema_migrations"
                ).fetchall()
            }
            pending = [m for m in _MIGRATIONS if m[0] not in applied]
            if not pending:
                if self._table_exists("job_records"):
                    cols = {
                        r["name"]
                        for r in self._conn.execute(
                            "PRAGMA table_info(job_records)"
                        ).fetchall()
                    }
                    if "printer_name" not in cols and 3 in applied:
                        self._conn.execute(
                            "ALTER TABLE job_records ADD COLUMN printer_name TEXT"
                        )
                        self._conn.commit()
                return

            self._backup_file_db()

            for version, name, up_sql, down_sql in pending:
                if name == "004_add_printer_name" and self._table_exists("job_records"):
                    cols = {
                        r["name"]
                        for r in self._conn.execute(
                            "PRAGMA table_info(job_records)"
                        ).fetchall()
                    }
                    if "printer_name" not in cols:
                        self._conn.executescript(up_sql)
                else:
                    self._conn.executescript(up_sql)
                self._conn.execute(
                    """
                    INSERT INTO schema_migrations (version, name, applied_at, down_sql)
                    VALUES (?, ?, ?, ?)
                    """,
                    (version, name, time.time(), down_sql),
                )
                self._conn.commit()

    def rollback_migration(self, version: int) -> bool:
        """Roll back an applied migration by version using its stored `down_sql`."""
        with self._lock:
            row = self._conn.execute(
                "SELECT version, down_sql FROM schema_migrations WHERE version = ?",
                (version,),
            ).fetchone()
            if row is None:
                return False

            self._conn.executescript(row["down_sql"])
            self._conn.execute(
                "DELETE FROM schema_migrations WHERE version = ?",
                (version,),
            )
            self._conn.commit()
            self._load_records_from_db()
            return True

    def _table_exists(self, table_name: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def _load_records_from_db(self) -> None:
        with self._lock:
            if not self._table_exists("job_records"):
                self._records = []
                return
            if self._table_exists("daily_closures"):
                today_str = datetime.now().strftime("%Y-%m-%d")
                self._conn.execute(
                    """
                    UPDATE job_records
                    SET closure_id = COALESCE(
                        (
                            SELECT MAX(dc.id)
                            FROM daily_closures dc
                            WHERE dc.date_str = job_records.date_str
                        ),
                        (
                            SELECT MAX(dc2.id)
                            FROM daily_closures dc2
                            WHERE dc2.date_str < ?
                        )
                    )
                    WHERE date_str < ?
                      AND closure_id IS NULL
                      AND date_str <= COALESCE(
                          (SELECT MAX(date_str) FROM daily_closures WHERE date_str < ?),
                          ''
                      )
                    """,
                    (today_str, today_str, today_str),
                )
                self._conn.commit()
            rows = self._conn.execute(
                "SELECT * FROM job_records ORDER BY id ASC"
            ).fetchall()
            self._records = [
                TransactionRecord(
                    job_id=row["job_id"],
                    tag=row["tag"],
                    mono_sheets=row["mono_sheets"],
                    color_sheets=row["color_sheets"],
                    total_sheets=row["total_sheets"],
                    price=row["price"],
                    payment_method=row["payment_method"],
                    pages=row["pages"],
                    timestamp=row["timestamp"],
                    date_str=row["date_str"],
                    time_str=row["time_str"],
                    hour=row["hour"],
                    duplex=bool(row["duplex"]) if row["duplex"] is not None else None,
                    copies=row["copies"],
                    status=row["status"],
                    filename=row["filename"],
                    after_closure=bool(row["after_closure"]),
                    closure_id=row["closure_id"],
                    history_hidden=(
                        bool(row["history_hidden"])
                        if "history_hidden" in row.keys()  # noqa: SIM118
                        else False
                    ),
                    printer_name=(
                        row["printer_name"]
                        if "printer_name" in row.keys()  # noqa: SIM118
                        else None
                    ),
                )
                for row in rows
            ]

    def is_day_locked(self, date_str: str) -> bool:
        """Return True if the given date has been closed and locked."""
        target = date_str.strip()
        with self._lock:
            if not self._table_exists("daily_closures"):
                return False
            row = self._conn.execute(
                "SELECT 1 FROM daily_closures WHERE date_str = ?",
                (target,),
            ).fetchone()
            if row is not None:
                return True
            if self._table_exists("job_records"):
                locked_row = self._conn.execute(
                    "SELECT 1 FROM job_records WHERE date_str = ? AND closure_id IS NOT NULL LIMIT 1",
                    (target,),
                ).fetchone()
                return locked_row is not None
            return False

    def record_transaction(
        self,
        job_id: str,
        tag: str,
        mono_sheets: int,
        color_sheets: int,
        total_sheets: int,
        price: float,
        payment_method: str = "cash",
        pages: int = 0,
        duplex: bool | None = None,
        copies: int | None = None,
        status: str = "completed",
        filename: str | None = None,
        printer_name: str | None = None,
    ) -> dict[str, Any]:
        """
        Record a print job (completed, cancelled, or error) in the accounting ledger.
        """
        now = time.time()
        dt = datetime.fromtimestamp(now)
        date_str = dt.strftime("%Y-%m-%d")
        time_str = dt.strftime("%H:%M:%S")
        hour = dt.hour

        norm_status = (status or "completed").strip().lower()
        m_sheets = max(0, int(mono_sheets))
        c_sheets = max(0, int(color_sheets))
        t_sheets = max(m_sheets + c_sheets, int(total_sheets))

        if norm_status != "completed":
            rnd_price = 0.0
        else:
            try:
                f_price = float(price) if price is not None else 0.0
                if not math.isfinite(f_price) or f_price < 0.0:
                    rnd_price = 0.0
                else:
                    rnd_price = round(min(1_000_000_000.0, f_price), 2)
            except (ValueError, TypeError):
                rnd_price = 0.0

        meth = (payment_method or "cash").strip().lower()
        p_pages = max(0, int(pages))
        duplex_db = None if duplex is None else (1 if duplex else 0)
        safe_filename: str | None = None
        clean_printer = (
            printer_name.strip()
            if isinstance(printer_name, str) and printer_name.strip()
            else None
        )

        with self._lock:
            is_closed_day = (
                self._conn.execute(
                    "SELECT 1 FROM daily_closures WHERE date_str = ?",
                    (date_str,),
                ).fetchone()
                is not None
            )
            after_closure = is_closed_day
            closure_id = None

            try:
                self._conn.execute(
                    """
                    INSERT INTO job_records (
                        job_id, tag, filename, pages, mono_sheets, color_sheets,
                        total_sheets, duplex, copies, price, payment_method, status,
                        timestamp, date_str, time_str, hour, after_closure, closure_id,
                        history_hidden, printer_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(job_id),
                        str(tag),
                        safe_filename,
                        p_pages,
                        m_sheets,
                        c_sheets,
                        t_sheets,
                        duplex_db,
                        copies,
                        rnd_price,
                        meth,
                        norm_status,
                        now,
                        date_str,
                        time_str,
                        hour,
                        1 if after_closure else 0,
                        closure_id,
                        0,
                        clean_printer,
                    ),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

            record = TransactionRecord(
                job_id=str(job_id),
                tag=str(tag),
                mono_sheets=m_sheets,
                color_sheets=c_sheets,
                total_sheets=t_sheets,
                price=rnd_price,
                payment_method=meth,
                pages=p_pages,
                timestamp=now,
                date_str=date_str,
                time_str=time_str,
                hour=hour,
                duplex=duplex,
                copies=copies,
                status=norm_status,
                filename=safe_filename,
                after_closure=after_closure,
                closure_id=closure_id,
                history_hidden=False,
                printer_name=clean_printer,
            )
            self._records.append(record)

        return {
            "job_id": record.job_id,
            "tag": record.tag,
            "mono_sheets": record.mono_sheets,
            "color_sheets": record.color_sheets,
            "total_sheets": record.total_sheets,
            "price": record.price,
            "payment_method": record.payment_method,
            "pages": record.pages,
            "date": record.date_str,
            "time": record.time_str,
            "status": record.status,
            "duplex": record.duplex,
            "copies": record.copies,
            "after_closure": record.after_closure,
            "printer_name": record.printer_name,
        }

    def get_daily_report(self, date_str: str | None = None) -> dict[str, Any]:
        """
        Generate comprehensive daily summary, hourly breakdown, and thermal Z-Report
        from completed print transactions.
        """
        with self._lock:
            target_date = (date_str or datetime.now().strftime("%Y-%m-%d")).strip()
            daily_txs = [
                r
                for r in self._records
                if r.date_str == target_date
                and r.status == "completed"
                and r.closure_id is None
            ]

            total_jobs = len(daily_txs)
            total_sheets = sum(r.total_sheets for r in daily_txs)
            mono_sheets = sum(r.mono_sheets for r in daily_txs)
            color_sheets = sum(r.color_sheets for r in daily_txs)
            total_revenue = round(sum(r.price for r in daily_txs), 2)

            mono_percent = (
                round((mono_sheets / total_sheets * 100), 1)
                if total_sheets > 0
                else 0.0
            )
            color_percent = (
                round((color_sheets / total_sheets * 100), 1)
                if total_sheets > 0
                else 0.0
            )
            mono_ratio = (
                round(mono_sheets / total_sheets, 4) if total_sheets > 0 else 0.0
            )
            color_ratio = (
                round(color_sheets / total_sheets, 4) if total_sheets > 0 else 0.0
            )

            payment_breakdown: dict[str, float] = {}
            printer_breakdown: dict[str, int] = {}
            for r in daily_txs:
                payment_breakdown[r.payment_method] = round(
                    payment_breakdown.get(r.payment_method, 0.0) + r.price, 2
                )
                if r.printer_name:
                    printer_breakdown[r.printer_name] = (
                        printer_breakdown.get(r.printer_name, 0) + 1
                    )

            hourly_distribution: list[dict[str, Any]] = []
            for h in range(24):
                h_txs = [r for r in daily_txs if r.hour == h]
                hourly_distribution.append(
                    {
                        "hour": h,
                        "jobs": len(h_txs),
                        "sheets": sum(r.total_sheets for r in h_txs),
                        "revenue": round(sum(r.price for r in h_txs), 2),
                    }
                )

            report_lines = [
                "=" * 40,
                "           ZEROPRINT KIOSK",
                "          GÜN SONU Z-RAPORU",
                "=" * 40,
                f"Tarih: {target_date:<13} Saat: {datetime.now().strftime('%H:%M:%S')}",
                f"Rapor No: Z-{target_date.replace('-', '')}",
                "-" * 40,
                "İŞ VE BASKI METRİKLERİ:",
                f"  Toplam İş Sayısı      : {total_jobs}",
                f"  Toplam Basılan Yaprak : {total_sheets} sf",
                f"  - Siyah/Beyaz (S/B)   : {mono_sheets} sf (%{mono_percent:.1f})",
                f"  - Renkli              : {color_sheets} sf (%{color_percent:.1f})",
                "-" * 40,
                "KASA & GELİR ÖZETİ:",
            ]
            if payment_breakdown:
                for meth, amt in sorted(payment_breakdown.items()):
                    report_lines.append(f"  {meth.capitalize():<22}: {amt:.2f} TL")
            else:
                report_lines.append("  Nakit (Cash)          : 0.00 TL")

            report_lines.extend(
                [
                    "-" * 40,
                    f"TOPLAM CİRO             : {total_revenue:.2f} TL",
                    "=" * 40,
                    "[GÜVENLİ VE SIFIR-İZLİ BASKI SİSTEMİ]",
                    "=" * 40,
                ]
            )
            receipt_text = "\n".join(report_lines)

            return {
                "date": target_date,
                "total_jobs": total_jobs,
                "total_sheets": total_sheets,
                "mono_sheets": mono_sheets,
                "color_sheets": color_sheets,
                "mono_percent": mono_percent,
                "color_percent": color_percent,
                "mono_ratio": mono_ratio,
                "color_ratio": color_ratio,
                "total_revenue": total_revenue,
                "payment_methods": payment_breakdown,
                "printer_breakdown": printer_breakdown,
                "hourly_distribution": hourly_distribution,
                "receipt_text": receipt_text,
            }

    def get_history(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return recent visible print transactions sorted newest first."""
        with self._lock:
            lim = max(1, min(limit, 500))
            visible_records = [r for r in self._records if not r.history_hidden]
            records = list(reversed(visible_records[-lim:])) if visible_records else []
            res: list[dict[str, Any]] = []
            for r in records:
                if r.color_sheets > 0 and r.mono_sheets > 0:
                    color_label = "Renkli + S/B"
                    is_color = True
                elif r.color_sheets > 0:
                    color_label = "Renkli"
                    is_color = True
                else:
                    color_label = "Siyah-Beyaz"
                    is_color = False

                res.append(
                    {
                        "job_id": r.job_id,
                        "tag": r.tag,
                        "price": r.price,
                        "is_color": is_color,
                        "color_label": color_label,
                        "mono_sheets": r.mono_sheets,
                        "color_sheets": r.color_sheets,
                        "total_sheets": r.total_sheets,
                        "pages": r.pages,
                        "payment_method": r.payment_method,
                        "status": r.status,
                        "duplex": r.duplex,
                        "copies": r.copies,
                        "after_closure": r.after_closure,
                        "printer_name": r.printer_name,
                        "timestamp": r.timestamp,
                        "date": r.date_str,
                        "time": r.time_str,
                    }
                )
            return res

    def clear_history(self, job_id: str | None = None) -> int:
        """
        Hide print history entries from the live history list without deleting
        underlying accounting/summary records.
        """
        with self._lock:
            if not self._table_exists("job_records"):
                return 0

            if job_id is not None:
                target_id = job_id.strip()
                if not target_id:
                    return 0
                try:
                    cursor = self._conn.execute(
                        """
                        UPDATE job_records
                        SET history_hidden = 1
                        WHERE job_id = ? AND history_hidden = 0
                        """,
                        (target_id,),
                    )
                    self._conn.commit()
                except Exception:
                    self._conn.rollback()
                    raise
                for r in self._records:
                    if r.job_id == target_id:
                        r.history_hidden = True
                return int(cursor.rowcount or 0)

            try:
                cursor = self._conn.execute(
                    """
                    UPDATE job_records
                    SET history_hidden = 1
                    WHERE history_hidden = 0
                    """
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            for r in self._records:
                r.history_hidden = True
            return int(cursor.rowcount or 0)

    def export_csv(self, date_str: str | None = None) -> str:
        """Export transaction records into CSV string format."""
        with self._lock:
            if date_str:
                target = date_str.strip()
                records = [r for r in self._records if r.date_str == target]
            else:
                records = list(self._records)

            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow(
                [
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
            )
            for r in records:
                writer.writerow(
                    [
                        f"{r.timestamp:.3f}",
                        r.date_str,
                        r.time_str,
                        _sanitize_csv_cell(r.job_id),
                        _sanitize_csv_cell(r.tag),
                        r.mono_sheets,
                        r.color_sheets,
                        r.total_sheets,
                        f"{r.price:.2f}",
                        _sanitize_csv_cell(r.payment_method),
                        r.pages,
                        _sanitize_csv_cell(r.printer_name or ""),
                    ]
                )
            return output.getvalue()

    def _summarize_unclosed_rows(self, target_date: str) -> dict[str, Any]:
        """Compute summary metrics from unclosed `job_records` for a date."""
        rows = self._conn.execute(
            """
            SELECT status, mono_sheets, color_sheets, price
            FROM job_records
            WHERE date_str = ? AND closure_id IS NULL
            """,
            (target_date,),
        ).fetchall()

        completed_jobs = 0
        cancelled_jobs = 0
        error_jobs = 0
        mono_sheets = 0
        color_sheets = 0
        system_revenue = 0.0

        for r in rows:
            st = (r["status"] or "completed").lower()
            if st == "completed":
                completed_jobs += 1
                mono_sheets += int(r["mono_sheets"] or 0)
                color_sheets += int(r["color_sheets"] or 0)
                system_revenue += float(r["price"] or 0.0)
            elif st == "cancelled":
                cancelled_jobs += 1
            elif st == "error":
                error_jobs += 1

        return {
            "completed_jobs": completed_jobs,
            "cancelled_jobs": cancelled_jobs,
            "error_jobs": error_jobs,
            "mono_sheets": mono_sheets,
            "color_sheets": color_sheets,
            "total_sheets": mono_sheets + color_sheets,
            "system_revenue": round(system_revenue, 2),
        }

    @staticmethod
    def _closure_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        """Convert a `daily_closures` database row to an API-ready dictionary."""
        mono = int(row["mono_sheets"] or 0)
        color = int(row["color_sheets"] or 0)
        return {
            "id": row["id"],
            "date_str": row["date_str"],
            "completed_jobs": row["completed_jobs"],
            "cancelled_jobs": row["cancelled_jobs"],
            "error_jobs": row["error_jobs"],
            "mono_sheets": mono,
            "color_sheets": color,
            "total_sheets": mono + color,
            "system_revenue": row["system_revenue"],
            "counted_amount": row["counted_amount"],
            "difference": row["difference"],
            "note": row["note"],
            "closed_at": row["closed_at"],
            "closed_at_str": row["closed_at_str"],
        }

    def get_closure_status(self, date_str: str | None = None) -> dict[str, Any]:
        """
        Return daily closure status, summary metrics, post-closure job count,
        and the most recent unclosed previous date if any.
        Supports multiple shift/end-of-day closures on the same date.
        """
        with self._lock:
            today_str = datetime.now().strftime("%Y-%m-%d")
            target_date = (date_str or today_str).strip()

            closure_rows = self._conn.execute(
                "SELECT * FROM daily_closures WHERE date_str = ? ORDER BY id DESC",
                (target_date,),
            ).fetchall()
            closures_list = [self._closure_row_to_dict(r) for r in closure_rows]
            latest_closure = closures_list[0] if closures_list else None

            open_summary = self._summarize_unclosed_rows(target_date)
            open_total_jobs = (
                int(open_summary["completed_jobs"])
                + int(open_summary["cancelled_jobs"])
                + int(open_summary["error_jobs"])
            )

            if latest_closure is not None:
                after_row = self._conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM job_records
                    WHERE date_str = ?
                      AND after_closure = 1
                      AND closure_id IS NULL
                      AND status = 'completed'
                    """,
                    (target_date,),
                ).fetchone()
                after_closure_jobs = int(after_row["cnt"]) if after_row else 0
            else:
                after_closure_jobs = 0

            if latest_closure is not None and open_total_jobs == 0:
                is_closed = True
                closure_dict: dict[str, Any] | None = latest_closure
                summary = {
                    "completed_jobs": latest_closure["completed_jobs"],
                    "cancelled_jobs": latest_closure["cancelled_jobs"],
                    "error_jobs": latest_closure["error_jobs"],
                    "mono_sheets": latest_closure["mono_sheets"],
                    "color_sheets": latest_closure["color_sheets"],
                    "total_sheets": latest_closure["total_sheets"],
                    "system_revenue": latest_closure["system_revenue"],
                }
            else:
                is_closed = False
                closure_dict = None
                summary = open_summary

            prev_row = self._conn.execute(
                """
                SELECT MAX(date_str) AS prev_date
                FROM job_records
                WHERE date_str < ?
                  AND closure_id IS NULL
                  AND status = 'completed'
                  AND date_str > COALESCE(
                      (SELECT MAX(date_str) FROM daily_closures WHERE date_str < ?),
                      ''
                  )
                """,
                (today_str, today_str),
            ).fetchone()
            unclosed_previous_date = (
                prev_row["prev_date"]
                if prev_row is not None and prev_row["prev_date"] is not None
                else None
            )

            return {
                "date": target_date,
                "summary": summary,
                "open_summary": open_summary,
                "is_closed": is_closed,
                "closure": closure_dict,
                "last_closure": latest_closure,
                "closure_count": len(closures_list),
                "closures": closures_list,
                "after_closure_jobs": after_closure_jobs,
                "unclosed_previous_date": unclosed_previous_date,
            }

    def close_day(
        self,
        date_str: str | None,
        counted_amount: float,
        note: str = "",
    ) -> dict[str, Any]:
        """
        Close and lock currently unclosed transactions for the specified date (defaults to today).
        Multiple closures on the same date are allowed (e.g. midday shift + end-of-day).

        Raises:
            ValueError("INVALID_AMOUNT"): if counted_amount is NaN, Inf, negative, or non-numeric.
            ValueError("NOTE_REQUIRED"): if there is a cash discrepancy without a note.
        """
        try:
            raw_counted = float(counted_amount)
        except (ValueError, TypeError) as exc:
            raise ValueError("INVALID_AMOUNT") from exc
        if not math.isfinite(raw_counted) or raw_counted < 0.0:
            raise ValueError("INVALID_AMOUNT")

        with self._lock:
            target_date = (date_str or datetime.now().strftime("%Y-%m-%d")).strip()

            summary = self._summarize_unclosed_rows(target_date)
            system_revenue = float(summary["system_revenue"])
            counted_val = round(raw_counted, 2)
            difference = round(counted_val - system_revenue, 2)
            clean_note = (note or "").strip()

            if abs(difference) > 0.005 and not clean_note:
                raise ValueError("NOTE_REQUIRED")

            closed_at = time.time()
            closed_at_str = datetime.fromtimestamp(closed_at).strftime(
                "%Y-%m-%d %H:%M:%S"
            )

            try:
                cursor = self._conn.execute(
                    """
                    INSERT INTO daily_closures (
                        date_str, completed_jobs, cancelled_jobs, error_jobs,
                        mono_sheets, color_sheets, system_revenue, counted_amount,
                        difference, note, closed_at, closed_at_str
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        target_date,
                        summary["completed_jobs"],
                        summary["cancelled_jobs"],
                        summary["error_jobs"],
                        summary["mono_sheets"],
                        summary["color_sheets"],
                        system_revenue,
                        counted_val,
                        difference,
                        clean_note,
                        closed_at,
                        closed_at_str,
                    ),
                )
                closure_id = int(cursor.lastrowid)

                self._conn.execute(
                    """
                    UPDATE job_records
                    SET closure_id = ?
                    WHERE date_str <= ? AND closure_id IS NULL
                    """,
                    (closure_id, target_date),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

            for r in self._records:
                if r.date_str <= target_date and r.closure_id is None:
                    r.closure_id = closure_id

            closure_dict: dict[str, Any] = {
                "id": closure_id,
                "date_str": target_date,
                "completed_jobs": summary["completed_jobs"],
                "cancelled_jobs": summary["cancelled_jobs"],
                "error_jobs": summary["error_jobs"],
                "mono_sheets": summary["mono_sheets"],
                "color_sheets": summary["color_sheets"],
                "total_sheets": summary["total_sheets"],
                "system_revenue": system_revenue,
                "counted_amount": counted_val,
                "difference": difference,
                "note": clean_note,
                "closed_at": closed_at,
                "closed_at_str": closed_at_str,
            }

            receipt_lines = [
                "=" * 40,
                "           ZEROPRINT KIOSK",
                "        GÜN SONU KAPANIŞ FİŞİ",
                "=" * 40,
                f"Kapanış Tarihi : {target_date}",
                f"Kapanış Zamanı : {closed_at_str}",
                f"Kapanış No     : #{closure_id}",
                "-" * 40,
                f"Tamamlanan İş  : {summary['completed_jobs']}",
                f"İptal Edilen   : {summary['cancelled_jobs']}",
                f"Hatalı İş      : {summary['error_jobs']}",
                f"S/B Yaprak     : {summary['mono_sheets']} sf",
                f"Renkli Yaprak  : {summary['color_sheets']} sf",
                f"Toplam Yaprak  : {summary['total_sheets']} sf",
                "-" * 40,
                f"Sistem Cirosu  : {system_revenue:.2f} TL",
                f"Sayılan Kasa   : {counted_val:.2f} TL",
                f"Kasa Farkı     : {difference:+.2f} TL",
            ]
            if clean_note:
                receipt_lines.append(f"Not            : {clean_note}")
            receipt_lines.extend(
                [
                    "=" * 40,
                    "    GÜN KİLİTLENDİ - ZEROPRINT",
                    "=" * 40,
                ]
            )
            receipt_text = "\n".join(receipt_lines)

            return {
                "closure": closure_dict,
                "receipt_text": receipt_text,
            }

    @staticmethod
    def _resolve_period_ranges(
        period: str = "week",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> tuple[str, date, date, date, date, str]:
        """Resolve current and previous date ranges for the requested period."""
        norm_period = (period or "week").strip().lower()
        today = datetime.now().date()

        if norm_period == "today":
            curr_start = today
            curr_end = today
            prev_start = today - timedelta(days=1)
            prev_end = prev_start
            comparison_label = "Düne göre"
        elif norm_period == "week":
            curr_start = today - timedelta(days=today.weekday())
            curr_end = curr_start + timedelta(days=6)
            prev_start = curr_start - timedelta(days=7)
            prev_end = curr_end - timedelta(days=7)
            comparison_label = "Geçen haftaya göre"
        elif norm_period == "month":
            curr_start = today.replace(day=1)
            last_day = calendar.monthrange(today.year, today.month)[1]
            curr_end = today.replace(day=last_day)
            prev_end = curr_start - timedelta(days=1)
            prev_start = prev_end.replace(day=1)
            comparison_label = "Geçen aya göre"
        elif norm_period == "custom":
            if not start_date or not end_date:
                raise ValueError("CUSTOM_RANGE_REQUIRED")
            try:
                curr_start = date.fromisoformat(start_date.strip())
                curr_end = date.fromisoformat(end_date.strip())
            except ValueError as exc:
                raise ValueError("INVALID_DATE_FORMAT") from exc
            if curr_start > curr_end:
                raise ValueError("INVALID_DATE_RANGE")
            span_days = (curr_end - curr_start).days + 1
            prev_end = curr_start - timedelta(days=1)
            prev_start = prev_end - timedelta(days=span_days - 1)
            comparison_label = "Önceki döneme göre"
        else:
            raise ValueError("INVALID_PERIOD")

        return (
            norm_period,
            curr_start,
            curr_end,
            prev_start,
            prev_end,
            comparison_label,
        )

    def _query_period_aggregates(
        self, start_str: str, end_str: str
    ) -> tuple[float, int, int, int, float]:
        """Return (revenue, job_count, mono_sheets, color_sheets, avg_ticket) for completed jobs."""
        row = self._conn.execute(
            """
            SELECT
                COALESCE(SUM(price), 0.0) AS revenue,
                COUNT(*) AS job_count,
                COALESCE(SUM(mono_sheets), 0) AS mono_sheets,
                COALESCE(SUM(color_sheets), 0) AS color_sheets
            FROM job_records
            WHERE status = 'completed' AND date_str BETWEEN ? AND ?
            """,
            (start_str, end_str),
        ).fetchone()

        revenue = round(float(row["revenue"] or 0.0), 2)
        job_count = int(row["job_count"] or 0)
        mono_sheets = int(row["mono_sheets"] or 0)
        color_sheets = int(row["color_sheets"] or 0)
        avg_ticket = round(revenue / job_count, 2) if job_count > 0 else 0.0
        return revenue, job_count, mono_sheets, color_sheets, avg_ticket

    @staticmethod
    def _calc_change_pct(curr: float, prev: float) -> int | None:
        if prev <= 0:
            return None
        return round(((curr - prev) / prev) * 100)

    def get_summary_report(
        self,
        period: str = "week",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """
        Generate period-based summary KPIs, previous-period comparison,
        daily revenue series, hourly density, and daily closures list.
        """
        (
            norm_period,
            curr_start,
            curr_end,
            prev_start,
            prev_end,
            comparison_label,
        ) = self._resolve_period_ranges(period, start_date, end_date)

        start_str = curr_start.isoformat()
        end_str = curr_end.isoformat()
        prev_start_str = prev_start.isoformat()
        prev_end_str = prev_end.isoformat()

        day_names = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")

        with self._lock:
            (
                revenue,
                job_count,
                mono_sheets,
                color_sheets,
                avg_ticket,
            ) = self._query_period_aggregates(start_str, end_str)

            (
                prev_revenue,
                prev_job_count,
                _,
                _,
                prev_avg_ticket,
            ) = self._query_period_aggregates(prev_start_str, prev_end_str)

            if prev_job_count == 0:
                has_comparison = False
                revenue_change_pct = None
                jobs_change_pct = None
                avg_change_pct = None
            else:
                has_comparison = True
                revenue_change_pct = self._calc_change_pct(revenue, prev_revenue)
                jobs_change_pct = self._calc_change_pct(job_count, prev_job_count)
                avg_change_pct = self._calc_change_pct(avg_ticket, prev_avg_ticket)

            daily_rows = self._conn.execute(
                """
                SELECT date_str, COALESCE(SUM(price), 0.0) AS revenue
                FROM job_records
                WHERE status = 'completed' AND date_str BETWEEN ? AND ?
                GROUP BY date_str
                """,
                (start_str, end_str),
            ).fetchall()
            daily_map = {
                r["date_str"]: round(float(r["revenue"] or 0.0), 2) for r in daily_rows
            }

            daily_revenue: list[dict[str, Any]] = []
            cursor_date = curr_start
            while cursor_date <= curr_end:
                d_str = cursor_date.isoformat()
                daily_revenue.append(
                    {
                        "date": d_str,
                        "label": day_names[cursor_date.weekday()],
                        "revenue": daily_map.get(d_str, 0.0),
                    }
                )
                cursor_date += timedelta(days=1)

            hourly_rows = self._conn.execute(
                """
                SELECT hour, COUNT(*) AS jobs
                FROM job_records
                WHERE status = 'completed' AND date_str BETWEEN ? AND ?
                GROUP BY hour
                """,
                (start_str, end_str),
            ).fetchall()
            hour_counts = {
                int(r["hour"]): int(r["jobs"] or 0)
                for r in hourly_rows
                if r["hour"] is not None
            }
            active_hours = set(range(8, 21)) | {
                h for h, cnt in hour_counts.items() if cnt > 0 and 0 <= h <= 23
            }
            hourly_density = [
                {
                    "hour": h,
                    "label": f"{h:02d}:00",
                    "jobs": hour_counts.get(h, 0),
                }
                for h in sorted(active_hours)
            ]

            closure_rows = self._conn.execute(
                """
                SELECT *
                FROM daily_closures
                WHERE date_str BETWEEN ? AND ?
                ORDER BY date_str DESC, id DESC
                """,
                (start_str, end_str),
            ).fetchall()
            printer_rows = self._conn.execute(
                """
                SELECT printer_name, COUNT(*) AS jobs
                FROM job_records
                WHERE status = 'completed'
                  AND date_str BETWEEN ? AND ?
                  AND printer_name IS NOT NULL
                  AND TRIM(printer_name) != ''
                GROUP BY printer_name
                ORDER BY jobs DESC, printer_name ASC
                """,
                (start_str, end_str),
            ).fetchall()
            printer_breakdown = [
                {"printer_name": r["printer_name"], "jobs": int(r["jobs"] or 0)}
                for r in printer_rows
            ]

            closures: list[dict[str, Any]] = [
                self._closure_row_to_dict(row) for row in closure_rows
            ]

        return {
            "period": norm_period,
            "start_date": start_str,
            "end_date": end_str,
            "previous_start_date": prev_start_str,
            "previous_end_date": prev_end_str,
            "comparison_label": comparison_label,
            "has_comparison": has_comparison,
            "revenue": revenue,
            "job_count": job_count,
            "mono_sheets": mono_sheets,
            "color_sheets": color_sheets,
            "total_sheets": mono_sheets + color_sheets,
            "avg_ticket": avg_ticket,
            "revenue_change_pct": revenue_change_pct,
            "jobs_change_pct": jobs_change_pct,
            "avg_change_pct": avg_change_pct,
            "daily_revenue": daily_revenue,
            "hourly_density": hourly_density,
            "printer_breakdown": printer_breakdown,
            "closures": closures,
        }

    def export_period_csv(
        self,
        period: str = "week",
        start_date: str | None = None,
        end_date: str | None = None,
        scope: str = "closures",
    ) -> bytes:
        """Export period closures or job records as UTF-8 BOM encoded CSV bytes."""
        _, curr_start, curr_end, _, _, _ = self._resolve_period_ranges(
            period, start_date, end_date
        )
        norm_scope = (scope or "closures").strip().lower()
        if norm_scope not in ("closures", "jobs"):
            raise ValueError("INVALID_SCOPE")

        start_str = curr_start.isoformat()
        end_str = curr_end.isoformat()

        output = io.StringIO()
        writer = csv.writer(output, delimiter=";")

        with self._lock:
            if norm_scope == "closures":
                writer.writerow(
                    [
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
                )
                rows = self._conn.execute(
                    """
                    SELECT
                        date_str, completed_jobs, cancelled_jobs, mono_sheets,
                        color_sheets, system_revenue, counted_amount, difference,
                        note, closed_at_str
                    FROM daily_closures
                    WHERE date_str BETWEEN ? AND ?
                    ORDER BY date_str DESC, id DESC
                    """,
                    (start_str, end_str),
                ).fetchall()
                for r in rows:
                    closed_at_display = str(r["closed_at_str"] or "").replace("T", " ")
                    writer.writerow(
                        [
                            r["date_str"],
                            int(r["completed_jobs"] or 0),
                            int(r["cancelled_jobs"] or 0),
                            int(r["mono_sheets"] or 0),
                            int(r["color_sheets"] or 0),
                            f"{float(r['system_revenue'] or 0.0):.2f}",
                            f"{float(r['counted_amount'] or 0.0):.2f}",
                            f"{float(r['difference'] or 0.0):.2f}",
                            _sanitize_csv_cell(r["note"] or ""),
                            _sanitize_csv_cell(closed_at_display),
                        ]
                    )
            else:
                writer.writerow(
                    [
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
                )
                rows = self._conn.execute(
                    """
                    SELECT
                        date_str, time_str, tag, status, pages, mono_sheets,
                        color_sheets, duplex, copies, price, printer_name
                    FROM job_records
                    WHERE date_str BETWEEN ? AND ?
                    ORDER BY date_str DESC, time_str DESC, id DESC
                    """,
                    (start_str, end_str),
                ).fetchall()
                for r in rows:
                    duplex_val = (
                        "Evet"
                        if r["duplex"] == 1
                        else ("Hayır" if r["duplex"] == 0 else "")
                    )
                    writer.writerow(
                        [
                            r["date_str"],
                            r["time_str"],
                            _sanitize_csv_cell(r["tag"] or ""),
                            _sanitize_csv_cell(r["status"] or ""),
                            int(r["pages"] or 0),
                            int(r["mono_sheets"] or 0),
                            int(r["color_sheets"] or 0),
                            duplex_val,
                            r["copies"] if r["copies"] is not None else "",
                            f"{float(r['price'] or 0.0):.2f}",
                            _sanitize_csv_cell(r["printer_name"] or ""),
                        ]
                    )

        return output.getvalue().encode("utf-8-sig")

    def reset_daily_ledger(self) -> None:
        """Reset unlocked accounting ledger entries."""
        with self._lock:
            if self._table_exists("job_records"):
                try:
                    self._conn.execute(
                        "DELETE FROM job_records WHERE closure_id IS NULL"
                    )
                    self._conn.commit()
                except Exception:
                    self._conn.rollback()
                    raise
            self._records = [r for r in self._records if r.closure_id is not None]


_global_accounting_store: AccountingStore | None = None
_accounting_lock = threading.Lock()


def get_accounting_store() -> AccountingStore:
    """Retrieve the global singleton AccountingStore instance."""
    global _global_accounting_store
    if _global_accounting_store is None:
        with _accounting_lock:
            if _global_accounting_store is None:
                env_path = os.environ.get("ZEROPRINT_DB_PATH")
                db_path: str | Path = (
                    env_path.strip()
                    if env_path and env_path.strip()
                    else Path("data/zeroprint.db")
                )
                _global_accounting_store = AccountingStore(db_path=db_path)
    return _global_accounting_store
