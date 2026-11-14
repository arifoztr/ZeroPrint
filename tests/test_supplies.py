"""Unit tests for ZeroPrint Hardware & Software Supplies Tracker (Step 7)."""

from __future__ import annotations

import concurrent.futures
import unittest

from core.supplies import (
    SuppliesTracker,
    get_supplies_tracker,
    reset_supplies_tracker,
)
from spooler.win_spooler import (
    PRINTER_STATUS_DOOR_OPEN,
    PRINTER_STATUS_NO_TONER,
    PRINTER_STATUS_OFFLINE,
    PRINTER_STATUS_PAPER_JAM,
    PRINTER_STATUS_PAPER_OUT,
    PRINTER_STATUS_TONER_LOW,
    decode_printer_status,
)


class TestSuppliesTracker(unittest.TestCase):
    """Test suite for SuppliesTracker capacity, thresholds, alerts, and refills."""

    def setUp(self) -> None:
        reset_supplies_tracker()
        self.tracker = SuppliesTracker()

    def test_default_capacities_and_ok_status(self) -> None:
        """New tracker must start with default capacities and 'ok' status."""
        status = self.tracker.get_status()

        self.assertEqual(self.tracker.paper_capacity, 500)
        self.assertEqual(self.tracker.paper_remaining, 500)
        self.assertEqual(status["paper"]["percent"], 100.0)
        self.assertEqual(status["paper"]["status"], "ok")
        self.assertEqual(status["paper"]["message"], "NORMAL")

        self.assertEqual(self.tracker.toner_mono_capacity, 2500)
        self.assertEqual(self.tracker.toner_mono_remaining, 2500)
        self.assertEqual(status["toner_mono"]["percent"], 100.0)
        self.assertEqual(status["toner_mono"]["status"], "ok")
        self.assertEqual(status["toner_mono"]["message"], "NORMAL")

        self.assertEqual(self.tracker.toner_color_capacity, 1500)
        self.assertEqual(self.tracker.toner_color_remaining, 1500)
        self.assertEqual(status["toner_color"]["percent"], 100.0)
        self.assertEqual(status["toner_color"]["status"], "ok")
        self.assertEqual(status["toner_color"]["message"], "NORMAL")

        self.assertEqual(status["hardware_alerts"], [])
        self.assertEqual(status["status_mask"], 0)

    def test_record_print_deductions(self) -> None:
        """Printing mono and color sheets deducts paper and corresponding toner levels."""
        self.tracker.record_print(mono_sheets=20, color_sheets=10)

        # Total paper used = 20 + 10 = 30
        self.assertEqual(self.tracker.paper_remaining, 470)
        # Mono toner deducted by 20
        self.assertEqual(self.tracker.toner_mono_remaining, 2480)
        # Color toner deducted by 10
        self.assertEqual(self.tracker.toner_color_remaining, 1490)

    def test_record_print_does_not_drop_below_zero(self) -> None:
        """Paper and toner levels must never drop below 0."""
        self.tracker.record_print(mono_sheets=3000, color_sheets=2000)

        self.assertEqual(self.tracker.paper_remaining, 0)
        self.assertEqual(self.tracker.toner_mono_remaining, 0)
        self.assertEqual(self.tracker.toner_color_remaining, 0)

    def test_paper_warning_and_critical_thresholds(self) -> None:
        """Paper < 15% (~75 sheets) triggers warning; 0 sheets triggers critical."""
        # 75 sheets remaining = 15.0% -> ok
        self.tracker.paper_remaining = 75
        status_75 = self.tracker.get_status()
        self.assertEqual(status_75["paper"]["status"], "ok")

        # 74 sheets remaining = 14.8% -> warning
        self.tracker.paper_remaining = 74
        status_74 = self.tracker.get_status()
        self.assertEqual(status_74["paper"]["status"], "warning")
        self.assertEqual(status_74["paper"]["message"], "KÂĞIT AZALIYOR")

        # 0 sheets remaining -> critical
        self.tracker.paper_remaining = 0
        status_0 = self.tracker.get_status()
        self.assertEqual(status_0["paper"]["status"], "critical")
        self.assertEqual(status_0["paper"]["message"], "KÂĞIT BİTTİ")

    def test_toner_mono_warning_and_critical_thresholds(self) -> None:
        """Mono toner < 10% (250 pages) triggers warning; 0 triggers critical."""
        # 250 remaining = 10.0% -> ok
        self.tracker.toner_mono_remaining = 250
        status_250 = self.tracker.get_status()
        self.assertEqual(status_250["toner_mono"]["status"], "ok")

        # 249 remaining = 9.96% -> warning
        self.tracker.toner_mono_remaining = 249
        status_249 = self.tracker.get_status()
        self.assertEqual(status_249["toner_mono"]["status"], "warning")
        self.assertEqual(status_249["toner_mono"]["message"], "TONER AZALIYOR")

        # 0 remaining -> critical
        self.tracker.toner_mono_remaining = 0
        status_0 = self.tracker.get_status()
        self.assertEqual(status_0["toner_mono"]["status"], "critical")
        self.assertEqual(status_0["toner_mono"]["message"], "TONER BİTTİ")

    def test_toner_color_warning_and_critical_thresholds(self) -> None:
        """Color toner < 10% (150 pages) triggers warning; 0 triggers critical."""
        # 150 remaining = 10.0% -> ok
        self.tracker.toner_color_remaining = 150
        status_150 = self.tracker.get_status()
        self.assertEqual(status_150["toner_color"]["status"], "ok")

        # 149 remaining = 9.93% -> warning
        self.tracker.toner_color_remaining = 149
        status_149 = self.tracker.get_status()
        self.assertEqual(status_149["toner_color"]["status"], "warning")
        self.assertEqual(status_149["toner_color"]["message"], "RENKLİ TONER AZALIYOR")

        # 0 remaining -> critical
        self.tracker.toner_color_remaining = 0
        status_0 = self.tracker.get_status()
        self.assertEqual(status_0["toner_color"]["status"], "critical")
        self.assertEqual(status_0["toner_color"]["message"], "RENKLİ TONER BİTTİ")

    def test_reload_paper(self) -> None:
        """reload_paper resets paper to target capacity."""
        self.tracker.paper_remaining = 10
        self.tracker.reload_paper(500)
        self.assertEqual(self.tracker.paper_remaining, 500)
        self.assertEqual(self.tracker.paper_capacity, 500)

        # Custom capacity reload
        self.tracker.reload_paper(250)
        self.assertEqual(self.tracker.paper_remaining, 250)
        self.assertEqual(self.tracker.paper_capacity, 250)

    def test_reload_toner_variations(self) -> None:
        """reload_toner supports 'mono', 'color', and 'all'."""
        self.tracker.toner_mono_remaining = 50
        self.tracker.toner_color_remaining = 20

        # Reload mono
        self.tracker.reload_toner("mono")
        self.assertEqual(self.tracker.toner_mono_remaining, 2500)
        self.assertEqual(self.tracker.toner_color_remaining, 20)

        # Reload color
        self.tracker.reload_toner("color")
        self.assertEqual(self.tracker.toner_color_remaining, 1500)

        # Deplete both and reload all
        self.tracker.toner_mono_remaining = 10
        self.tracker.toner_color_remaining = 10
        self.tracker.reload_toner("all")
        self.assertEqual(self.tracker.toner_mono_remaining, 2500)
        self.assertEqual(self.tracker.toner_color_remaining, 1500)

        # Invalid item raises ValueError
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("unknown_item")

    def test_hardware_status_flags_decoding(self) -> None:
        """Spooler hardware bitmasks are decoded into Turkish alert messages."""
        # Individual flags
        self.assertEqual(
            decode_printer_status(PRINTER_STATUS_PAPER_OUT),
            ["Yazıcıda kâğıt bitti"],
        )
        self.assertEqual(
            decode_printer_status(PRINTER_STATUS_PAPER_JAM),
            ["Kâğıt sıkışması"],
        )
        self.assertEqual(
            decode_printer_status(PRINTER_STATUS_TONER_LOW),
            ["Toner seviyesi düşük"],
        )
        self.assertEqual(
            decode_printer_status(PRINTER_STATUS_NO_TONER),
            ["Toner bitti"],
        )
        self.assertEqual(
            decode_printer_status(PRINTER_STATUS_DOOR_OPEN),
            ["Kapak açık"],
        )

        # Combined mask: Paper jam + Door open + Offline
        combined = (
            PRINTER_STATUS_PAPER_JAM | PRINTER_STATUS_DOOR_OPEN | PRINTER_STATUS_OFFLINE
        )
        alerts = decode_printer_status(combined)
        self.assertIn("Kâğıt sıkışması", alerts)
        self.assertIn("Kapak açık", alerts)
        self.assertIn("Yazıcı çevrimdışı", alerts)

    def test_hardware_flags_impact_on_supplies_status(self) -> None:
        """Hardware flags (e.g. PRINTER_STATUS_PAPER_OUT) override software status to critical."""
        # Paper remaining is 500, but printer hardware reports PAPER_OUT
        status = self.tracker.get_status(PRINTER_STATUS_PAPER_OUT)
        self.assertEqual(status["paper"]["status"], "critical")
        self.assertEqual(status["paper"]["message"], "KÂĞIT BİTTİ")
        self.assertIn("Yazıcıda kâğıt bitti", status["hardware_alerts"])

        # Mono toner remaining is 2500, but hardware reports TONER_LOW
        status_low = self.tracker.get_status(PRINTER_STATUS_TONER_LOW)
        self.assertEqual(status_low["toner_mono"]["status"], "warning")
        self.assertEqual(status_low["toner_mono"]["message"], "TONER AZALIYOR")

        # Hardware reports NO_TONER
        status_no = self.tracker.get_status(PRINTER_STATUS_NO_TONER)
        self.assertEqual(status_no["toner_mono"]["status"], "critical")
        self.assertEqual(status_no["toner_mono"]["message"], "TONER BİTTİ")

    def test_reset_tracker(self) -> None:
        """reset_tracker restores default capacities and remaining counts."""
        self.tracker.record_print(400, 300)
        self.tracker.reset_tracker()

        self.assertEqual(self.tracker.paper_remaining, 500)
        self.assertEqual(self.tracker.toner_mono_remaining, 2500)
        self.assertEqual(self.tracker.toner_color_remaining, 1500)

    def test_singleton_get_and_reset(self) -> None:
        """get_supplies_tracker returns a singleton instance and reset_supplies_tracker works."""
        t1 = get_supplies_tracker()
        t2 = get_supplies_tracker()
        self.assertIs(t1, t2)

        t1.record_print(100, 50)
        self.assertEqual(t2.paper_remaining, 350)

        reset_supplies_tracker()
        self.assertEqual(t1.paper_remaining, 500)

    def test_thread_safety_concurrent_print_records(self) -> None:
        """Concurrent calls to record_print must remain thread-safe without race conditions."""
        tracker = SuppliesTracker(
            paper_capacity=10000,
            toner_mono_capacity=10000,
            toner_color_capacity=10000,
        )

        def worker() -> None:
            for _ in range(50):
                tracker.record_print(mono_sheets=2, color_sheets=1)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(worker) for _ in range(8)]
            for f in futures:
                f.result()

        # 8 workers * 50 iterations = 400 operations
        # Each operation: mono=2, color=1, paper=3
        # Total paper deducted: 400 * 3 = 1200 -> remaining 8800
        # Total mono deducted: 400 * 2 = 800 -> remaining 9200
        # Total color deducted: 400 * 1 = 400 -> remaining 9600
        self.assertEqual(tracker.paper_remaining, 8800)
        self.assertEqual(tracker.toner_mono_remaining, 9200)
        self.assertEqual(tracker.toner_color_remaining, 9600)

    def test_zero_and_negative_capacities_rejected(self) -> None:
        """Zero and negative capacities must raise ValueError on initialization and reload."""
        with self.assertRaises(ValueError):
            SuppliesTracker(paper_capacity=0)
        with self.assertRaises(ValueError):
            SuppliesTracker(paper_capacity=-100)
        with self.assertRaises(ValueError):
            SuppliesTracker(toner_mono_capacity=0)
        with self.assertRaises(ValueError):
            SuppliesTracker(toner_color_capacity=-50)

        # reload_paper with zero or negative
        with self.assertRaises(ValueError):
            self.tracker.reload_paper(0)
        with self.assertRaises(ValueError):
            self.tracker.reload_paper(-500)

        # reload_toner with zero or negative
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("mono", capacity=0)
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("mono", capacity=-100)
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("color", capacity=0)
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("color", capacity=-50)
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("all", capacity=0)
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("all", capacity=-1)

    def test_invalid_supply_item_name(self) -> None:
        """Unknown or empty supply items must raise ValueError."""
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("invalid_item")
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("")
        with self.assertRaises(ValueError):
            self.tracker.reload_toner("staples")
        with self.assertRaises(ValueError):
            self.tracker.reload_toner(None)  # type: ignore[arg-type]

    def test_massive_print_exceeding_capacity_clamps_at_zero(self) -> None:
        """Printing much more than available capacity clamps remaining amounts at 0 without going negative."""
        self.tracker.record_print(mono_sheets=50000, color_sheets=50000)
        self.assertEqual(self.tracker.paper_remaining, 0)
        self.assertEqual(self.tracker.toner_mono_remaining, 0)
        self.assertEqual(self.tracker.toner_color_remaining, 0)

        # Negative prints must not increase paper/toner counts
        self.tracker.record_print(mono_sheets=-100, color_sheets=-50)
        self.assertEqual(self.tracker.paper_remaining, 0)
        self.assertEqual(self.tracker.toner_mono_remaining, 0)
        self.assertEqual(self.tracker.toner_color_remaining, 0)

    def test_windows_spooler_all_bitmasks_and_unknown_flags(self) -> None:
        """0xFFFFFFFF bitmask, unknown flags, and invalid inputs must decode safely without crash."""
        # All 32 bits set
        alerts_all = decode_printer_status(0xFFFFFFFF)
        self.assertGreater(len(alerts_all), 10)
        status_all = self.tracker.get_status(0xFFFFFFFF)
        self.assertEqual(status_all["paper"]["status"], "critical")
        self.assertEqual(status_all["toner_mono"]["status"], "critical")
        self.assertIn("Yazıcıda kâğıt bitti", status_all["hardware_alerts"])

        # Unknown high bit (e.g. 0x80000000)
        alerts_unknown = decode_printer_status(0x80000000)
        self.assertEqual(alerts_unknown, [])
        status_unknown = self.tracker.get_status(0x80000000)
        self.assertEqual(status_unknown["hardware_alerts"], [])

        # Non-integer / None inputs
        self.assertEqual(decode_printer_status(None), [])  # type: ignore[arg-type]
        status_none = self.tracker.get_status(None)  # type: ignore[arg-type]
        self.assertEqual(status_none["hardware_alerts"], [])

    def test_100_concurrent_threads_record_and_reload(self) -> None:
        """100 concurrent threads running record_print and reload_paper must not corrupt state."""
        tracker = SuppliesTracker(
            paper_capacity=1000,
            toner_mono_capacity=5000,
            toner_color_capacity=3000,
        )

        def worker(idx: int) -> None:
            if idx % 3 == 0:
                tracker.reload_paper(1000)
            elif idx % 3 == 1:
                tracker.record_print(mono_sheets=5, color_sheets=2)
            else:
                tracker.get_status()

        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
            futures = [executor.submit(worker, i) for i in range(100)]
            for f in futures:
                f.result()

        # State must remain valid and non-negative
        self.assertGreaterEqual(tracker.paper_remaining, 0)
        self.assertLessEqual(tracker.paper_remaining, tracker.paper_capacity)
        self.assertGreaterEqual(tracker.toner_mono_remaining, 0)
        self.assertGreaterEqual(tracker.toner_color_remaining, 0)


if __name__ == "__main__":
    unittest.main()
