"""
ZeroPrint RAM-Only Accounting & End-of-Day Z-Report Engine.

Maintains anonymous operational metrics in volatile memory for POS cash tracking,
daily auditing, and thermal receipt generation without compromising user privacy.

Strictly adheres to Zero-Trace (G-S5) compliance:
- Never persists or logs filenames, user IP addresses, or document payload bytes.
- Stores exclusively numeric counters, job tags, and financial totals in volatile RAM.
"""

from __future__ import annotations

import csv
import io
import math
import threading
import time
from dataclasses import dataclass
from datetime import datetime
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
    """Anonymous in-memory transaction record for print accounting."""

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


class AccountingStore:
    """
    Thread-safe ephemeral accounting ledger for kiosk operations and Z-Reports.

    All transaction records are maintained exclusively in volatile RAM.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: list[TransactionRecord] = []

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
    ) -> dict[str, Any]:
        """
        Record a finalized print job in the in-memory accounting ledger.

        Adheres strictly to the Zero-Trace rule:
        No filenames, contents, or client identities are stored.

        Args:
            job_id: Anonymous job identifier.
            tag: Visual kiosk queue tag (e.g. #01).
            mono_sheets: Total monochrome physical sheets printed.
            color_sheets: Total color physical sheets printed.
            total_sheets: Total physical sheets consumed.
            price: Financial amount charged in TRY (₺).
            payment_method: Method used ('cash', 'pos_card', 'qr', etc.).
            pages: Total document pages processed.

        Returns:
            Dict summary of the recorded transaction.
        """
        now = time.time()
        dt = datetime.fromtimestamp(now)
        date_str = dt.strftime("%Y-%m-%d")
        time_str = dt.strftime("%H:%M:%S")
        hour = dt.hour

        m_sheets = max(0, int(mono_sheets))
        c_sheets = max(0, int(color_sheets))
        t_sheets = max(m_sheets + c_sheets, int(total_sheets))
        try:
            f_price = float(price) if price is not None else 0.0
            if not math.isfinite(f_price) or f_price < 0.0:
                rnd_price = 0.0
            else:
                rnd_price = round(min(1_000_000_000.0, f_price), 2)
        except (ValueError, TypeError):
            rnd_price = 0.0
        meth = (payment_method or "cash").strip().lower()

        record = TransactionRecord(
            job_id=str(job_id),
            tag=str(tag),
            mono_sheets=m_sheets,
            color_sheets=c_sheets,
            total_sheets=t_sheets,
            price=rnd_price,
            payment_method=meth,
            pages=max(0, int(pages)),
            timestamp=now,
            date_str=date_str,
            time_str=time_str,
            hour=hour,
        )

        with self._lock:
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
        }

    def get_daily_report(self, date_str: str | None = None) -> dict[str, Any]:
        """
        Generate comprehensive daily summary, hourly breakdown, and thermal Z-Report.

        Args:
            date_str: Target date in 'YYYY-MM-DD' format (defaults to current date).

        Returns:
            Dict containing job counts, sheet totals, color/mono ratios, revenue,
            hourly distribution (0..23), and receipt_text for thermal printing.
        """
        with self._lock:
            target_date = (date_str or datetime.now().strftime("%Y-%m-%d")).strip()
            daily_txs = [r for r in self._records if r.date_str == target_date]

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

            # Payment method breakdown
            payment_breakdown: dict[str, float] = {}
            for r in daily_txs:
                payment_breakdown[r.payment_method] = round(
                    payment_breakdown.get(r.payment_method, 0.0) + r.price, 2
                )

            # 24-hour hourly distribution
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

            # Monospace thermal receipt layout (ESC/POS compatible, ~40 columns)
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
                "hourly_distribution": hourly_distribution,
                "receipt_text": receipt_text,
            }

    def get_history(self, limit: int = 100) -> list[dict[str, Any]]:
        """
        Return recent completed print transactions from volatile memory.

        Adheres strictly to the Zero-Trace rule:
        Only anonymous operational metadata (job tag, price, color mode, timestamps) is returned.

        Args:
            limit: Maximum number of recent transactions to return.

        Returns:
            List of transaction dicts sorted newest first.
        """
        with self._lock:
            lim = max(1, min(limit, 500))
            records = list(reversed(self._records[-lim:])) if self._records else []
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
                        "timestamp": r.timestamp,
                        "date": r.date_str,
                        "time": r.time_str,
                    }
                )
            return res

    def export_csv(self, date_str: str | None = None) -> str:
        """
        Export transaction records into CSV string format.

        Args:
            date_str: Optional filter by 'YYYY-MM-DD'. If None, exports all records.

        Returns:
            CSV formatted text.
        """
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
                    ]
                )
            return output.getvalue()

    def reset_daily_ledger(self) -> None:
        """Reset and zeroize the accounting ledger."""
        with self._lock:
            self._records.clear()


_global_accounting_store: AccountingStore | None = None
_accounting_lock = threading.Lock()


def get_accounting_store() -> AccountingStore:
    """Retrieve the global singleton AccountingStore instance."""
    global _global_accounting_store
    if _global_accounting_store is None:
        with _accounting_lock:
            if _global_accounting_store is None:
                _global_accounting_store = AccountingStore()
    return _global_accounting_store
