"""ZeroPrint Synthetic Job Seeder (Yapay Is Olusturma Araci).

Populates the ZeroPrint accounting SQLite database with realistic mock print
jobs spread across recent days and business hours (08:00-20:59) so all
desktop kiosk charts (Daily Revenue, Hourly Density, Printer Breakdown)
render realistic data.

Usage:
    .venv\\Scripts\\python.exe tools/seed_mock_jobs.py
    .venv\\Scripts\\python.exe tools/seed_mock_jobs.py --count 150 --days 7
    .venv\\Scripts\\python.exe tools/seed_mock_jobs.py --count 100 --days 1 --db "C:\\ZeroPrint\\data\\zeroprint.db"
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.accounting import AccountingStore

DEFAULT_DESKTOP_EXE_DB = Path(r"C:\ZeroPrint\data\zeroprint.db")
DEFAULT_LOCAL_DB = PROJECT_ROOT / "data" / "zeroprint.db"

MONO_PRINTERS = ("HP LaserJet Mono", "Brother HL-L2350DW", "ZeroPrint_Virtual_Printer")
COLOR_PRINTERS = ("Epson EcoTank Color", "Canon PIXMA G3411")
PAYMENT_METHODS = ("cash", "cash", "cash", "card", "iban")

# Realistic print-shop hourly traffic weights from 08:00 to 20:00
BUSINESS_HOURS = list(range(8, 21))
HOUR_WEIGHTS = [4, 7, 10, 12, 13, 14, 15, 13, 11, 9, 7, 5, 3]


def resolve_default_db_path() -> Path:
    """Resolve default database path, preferring env var or installed desktop EXE DB."""
    env_path = os.environ.get("ZEROPRINT_DB_PATH", "").strip()
    if env_path:
        return Path(env_path)
    if DEFAULT_DESKTOP_EXE_DB.parent.exists():
        return DEFAULT_DESKTOP_EXE_DB
    return DEFAULT_LOCAL_DB


def pick_mock_datetime(
    rng: random.Random,
    now_dt: datetime,
    days: int,
) -> datetime:
    """Pick a realistic timestamp within the last `days` days and business hours."""
    day_offset = rng.randint(0, max(0, days - 1))
    target_date = (now_dt - timedelta(days=day_offset)).date()
    hour = rng.choices(BUSINESS_HOURS, weights=HOUR_WEIGHTS, k=1)[0]
    minute = rng.randint(0, 59)
    second = rng.randint(0, 59)
    return datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        hour,
        minute,
        second,
    )


def generate_mock_job_spec(rng: random.Random, index: int) -> dict[str, object]:
    """Build realistic parameters for one mock print job."""
    roll = rng.random()
    if roll < 0.82:
        status = "completed"
    elif roll < 0.95:
        status = "cancelled"
    else:
        status = "error"

    is_color = rng.random() < 0.25
    pages = rng.randint(1, 20)
    copies = rng.choices([1, 2, 3, 4], weights=[70, 18, 8, 4])[0]
    duplex = pages >= 2 and rng.random() < 0.45

    total_pages = pages * copies
    sheets = (total_pages + 1) // 2 if duplex else total_pages
    mono_sheets = 0 if is_color else sheets
    color_sheets = sheets if is_color else 0

    unit_price = 5.0 if is_color else 1.5
    price = round(sheets * unit_price, 2) if status == "completed" else 0.0

    printer = rng.choice(COLOR_PRINTERS if is_color else MONO_PRINTERS)
    payment_method = rng.choice(PAYMENT_METHODS)
    tag = f"#{(index % 99) + 1:02d}"

    return {
        "job_id": str(uuid.uuid4()),
        "tag": tag,
        "mono_sheets": mono_sheets,
        "color_sheets": color_sheets,
        "total_sheets": sheets,
        "price": price,
        "payment_method": payment_method,
        "pages": pages,
        "duplex": duplex,
        "copies": copies,
        "status": status,
        "printer_name": printer,
    }


def seed_jobs(
    db_path: Path,
    count: int,
    days: int = 7,
    seed: int | None = None,
) -> dict[str, object]:
    """Insert `count` synthetic print jobs distributed across `days` days."""
    if count <= 0:
        raise ValueError("count must be positive")
    if days <= 0:
        raise ValueError("days must be positive")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    store = AccountingStore(db_path=db_path)
    now_dt = datetime.now()

    counts = {"completed": 0, "cancelled": 0, "error": 0}
    daily_counts: dict[str, int] = {}
    total_revenue = 0.0

    try:
        today_str = now_dt.strftime("%Y-%m-%d")
        closure_id_by_date: dict[str, int] = {
            str(row[0]): int(row[1])
            for row in store._conn.execute(
                "SELECT date_str, MAX(id) FROM daily_closures GROUP BY date_str"
            ).fetchall()
        }

        for i in range(count):
            spec = generate_mock_job_spec(rng, i)
            record = store.record_transaction(**spec)  # type: ignore[arg-type]

            job_dt = pick_mock_datetime(rng, now_dt, days)
            date_str = job_dt.strftime("%Y-%m-%d")
            time_str = job_dt.strftime("%H:%M:%S")
            existing_closure_id = closure_id_by_date.get(date_str)
            after_closure = (
                1 if (date_str == today_str and existing_closure_id is not None) else 0
            )
            assigned_closure_id = existing_closure_id if date_str < today_str else None

            store._conn.execute(
                """
                UPDATE job_records
                SET timestamp = ?, date_str = ?, time_str = ?, hour = ?, after_closure = ?, closure_id = ?
                WHERE job_id = ?
                """,
                (
                    job_dt.timestamp(),
                    date_str,
                    time_str,
                    job_dt.hour,
                    after_closure,
                    assigned_closure_id,
                    record["job_id"],
                ),
            )

            status = str(record["status"])
            counts[status] = counts.get(status, 0) + 1
            daily_counts[date_str] = daily_counts.get(date_str, 0) + 1
            total_revenue += float(record["price"])

        store._conn.commit()

        # Close any remaining unclosed past dates created by the seeder so it never forces retroactive EOD prompts
        past_unclosed_dates = [
            str(row[0])
            for row in store._conn.execute(
                """
                SELECT DISTINCT date_str
                FROM job_records
                WHERE date_str < ? AND closure_id IS NULL
                ORDER BY date_str ASC
                """,
                (today_str,),
            ).fetchall()
        ]
        for past_date in past_unclosed_dates:
            summary = store._summarize_unclosed_rows(past_date)
            store.close_day(
                past_date,
                counted_amount=float(summary["system_revenue"]),
                note="Mock veri otomatik kapanış",
            )
    finally:
        store.close()

    return {
        "db_path": str(db_path),
        "total_inserted": count,
        "days": days,
        "counts": counts,
        "daily_counts": dict(sorted(daily_counts.items())),
        "total_revenue": round(total_revenue, 2),
    }


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="ZeroPrint muhasebe veritabanina son gunlere ve saatlere dagitilmis yapay baski isleri ekler."
    )
    parser.add_argument(
        "--count",
        type=int,
        default=100,
        help="Olusturulacak yapay is sayisi (varsayilan: 100)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Islerin dagitilacagi son gun sayisi (varsayilan: 7)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=resolve_default_db_path(),
        help="Hedef SQLite veritabani yolu (varsayilan: C:\\ZeroPrint\\data\\zeroprint.db)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Tekrarlanabilir rastgelelik icin seed degeri (opsiyonel)",
    )
    return parser.parse_args()


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    summary = seed_jobs(
        db_path=args.db,
        count=args.count,
        days=args.days,
        seed=args.seed,
    )
    counts: dict[str, int] = summary["counts"]  # type: ignore[assignment]
    daily_counts: dict[str, int] = summary["daily_counts"]  # type: ignore[assignment]
    print(f"DB: {summary['db_path']}")
    print(
        f"Eklenen is: {summary['total_inserted']} (son {summary['days']} gun) | "
        f"completed={counts['completed']}, cancelled={counts['cancelled']}, error={counts['error']}"
    )
    print(f"Eklenen toplam ciro: {summary['total_revenue']:.2f} TL")
    print(
        "Gunlere gore dagilim:", ", ".join(f"{d}: {n}" for d, n in daily_counts.items())
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
