"""Unit tests for Multi-Printer Smart Routing and Printer/Supplies Health Alerts."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from core.supplies import SuppliesTracker
from spooler.win_spooler import (
    PRINTER_STATUS_DOOR_OPEN,
    PRINTER_STATUS_ERROR,
    PRINTER_STATUS_NO_TONER,
    PRINTER_STATUS_OFFLINE,
    PRINTER_STATUS_PAPER_JAM,
    PRINTER_STATUS_PAPER_OUT,
    PRINTER_STATUS_TONER_LOW,
    PrinterInfo,
    WindowsSpooler,
    get_printer_alerts,
    infer_printer_color_support,
    resolve_target_printer,
    select_idle_printer_from_list,
    select_smart_printer,
)


class TestPrinterColorInference(unittest.TestCase):
    """Tests for infer_printer_color_support."""

    @patch("spooler.win_spooler.win32print", None)
    def test_explicit_supports_color_overrides_name(self) -> None:
        p_color = PrinterInfo(name="HP LaserJet Pro Mono", supports_color=True)
        p_mono = PrinterInfo(name="Epson EcoTank Color", supports_color=False)
        self.assertTrue(infer_printer_color_support(p_color))
        self.assertFalse(infer_printer_color_support(p_mono))

    @patch("spooler.win_spooler.win32print", None)
    def test_name_heuristics_color_and_mono(self) -> None:
        color_names = [
            "HP Color LaserJet M454",
            "Canon PIXMA G3411",
            "Epson EcoTank L3150",
            "HP DeskJet 2710",
            "HP OfficeJet Pro 9010",
            "Renkli Yazici 1",
            "CMYK Proofing",
            "Brother Inkjet DCP",
        ]
        for name in color_names:
            with self.subTest(name=name):
                self.assertTrue(infer_printer_color_support(PrinterInfo(name=name)))

        mono_names = [
            "HP LaserJet Pro M404dn",
            "Brother HL-L2350DW Mono",
            "Xerox B210 B/W",
            "Canon S/B Lazer",
            "Unknown Generic Printer",
        ]
        for name in mono_names:
            with self.subTest(name=name):
                self.assertFalse(infer_printer_color_support(PrinterInfo(name=name)))

    @patch("spooler.win_spooler.win32print")
    def test_win32_dc_colordevice_used_when_available(
        self, mock_win32print: MagicMock
    ) -> None:
        mock_win32print.DeviceCapabilities.return_value = 1
        self.assertTrue(infer_printer_color_support(PrinterInfo(name="Generic Device")))
        mock_win32print.DeviceCapabilities.return_value = 0
        self.assertFalse(
            infer_printer_color_support(PrinterInfo(name="Generic Color Device"))
        )


class TestPrinterAlerts(unittest.TestCase):
    """Tests for get_printer_alerts."""

    def test_ready_online_printer_has_no_alerts(self) -> None:
        printer = PrinterInfo(name="HP_LaserJet", status=0, is_ready=True)
        self.assertTrue(printer.is_online)
        self.assertEqual(get_printer_alerts(printer), [])

    def test_hardware_bitmasks_produce_turkish_alerts(self) -> None:
        mask = (
            PRINTER_STATUS_OFFLINE
            | PRINTER_STATUS_ERROR
            | PRINTER_STATUS_PAPER_OUT
            | PRINTER_STATUS_NO_TONER
            | PRINTER_STATUS_TONER_LOW
            | PRINTER_STATUS_PAPER_JAM
            | PRINTER_STATUS_DOOR_OPEN
        )
        printer = PrinterInfo(name="Canon_Office", status=mask, is_ready=False)
        self.assertFalse(printer.is_online)

        alerts = get_printer_alerts(printer)
        codes = {a["code"] for a in alerts}
        self.assertEqual(
            codes,
            {
                "offline",
                "error",
                "paper_out",
                "no_toner",
                "toner_low",
                "paper_jam",
                "door_open",
            },
        )
        for alert in alerts:
            self.assertEqual(alert["printer"], "Canon_Office")
            self.assertIn(alert["severity"], ("critical", "warning", "info"))
            self.assertTrue(alert["message"])

    def test_explicit_is_online_false_adds_offline_alert(self) -> None:
        printer = PrinterInfo(
            name="Epson_L3150", status=0, is_ready=True, is_online=False
        )
        alerts = get_printer_alerts(printer)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["code"], "offline")
        self.assertEqual(alerts[0]["severity"], "critical")
        self.assertEqual(alerts[0]["printer"], "Epson_L3150")


class TestSmartRouting(unittest.TestCase):
    """Tests for color/mono smart routing, failover, and virtual filtering."""

    def setUp(self) -> None:
        self.spooler = MagicMock(spec=WindowsSpooler)

    def test_color_job_prefers_ready_color_printer_over_default_mono(self) -> None:
        printers = [
            PrinterInfo(
                name="HP LaserJet M404",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
            PrinterInfo(
                name="Epson EcoTank L3150",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=True,
            ),
        ]
        self.spooler.list_printers.return_value = printers

        chosen = resolve_target_printer(self.spooler, "auto", color=True)
        self.assertEqual(chosen, "Epson EcoTank L3150")

        smart = select_smart_printer(self.spooler, "auto", color=True)
        self.assertEqual(smart["printer"], "Epson EcoTank L3150")
        self.assertIn("renkli", smart["routing_reason"].lower())
        self.assertEqual(smart["alerts"], [])

    def test_mono_job_prefers_ready_mono_laser_over_default_color(self) -> None:
        printers = [
            PrinterInfo(
                name="Canon PIXMA G3411",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=True,
            ),
            PrinterInfo(
                name="HP LaserJet Pro",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
        ]
        self.spooler.list_printers.return_value = printers

        chosen = resolve_target_printer(self.spooler, None, color=False)
        self.assertEqual(chosen, "HP LaserJet Pro")

        smart = select_smart_printer(self.spooler, None, color=False)
        self.assertEqual(smart["printer"], "HP LaserJet Pro")
        self.assertIn("mono", smart["routing_reason"].lower())

    def test_color_job_falls_back_to_ready_mono_when_color_printer_offline(
        self,
    ) -> None:
        printers = [
            PrinterInfo(
                name="Epson EcoTank Color",
                is_default=True,
                status=PRINTER_STATUS_OFFLINE,
                is_ready=False,
                supports_color=True,
            ),
            PrinterInfo(
                name="HP LaserJet Mono",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
        ]
        self.spooler.list_printers.return_value = printers

        smart = select_smart_printer(self.spooler, "auto", color=True)
        self.assertEqual(smart["printer"], "HP LaserJet Mono")
        codes = {a["code"] for a in smart["alerts"]}
        self.assertIn("offline", codes)
        self.assertIn("color_fallback_mono", codes)

    def test_failover_on_paper_out_no_toner_and_paper_jam(self) -> None:
        printers = [
            PrinterInfo(
                name="Printer_PaperOut",
                is_default=True,
                status=PRINTER_STATUS_PAPER_OUT,
                is_ready=False,
                supports_color=False,
            ),
            PrinterInfo(
                name="Printer_NoToner",
                is_default=False,
                status=PRINTER_STATUS_NO_TONER,
                is_ready=False,
                supports_color=False,
            ),
            PrinterInfo(
                name="Printer_PaperJam",
                is_default=False,
                status=PRINTER_STATUS_PAPER_JAM,
                is_ready=False,
                supports_color=False,
            ),
            PrinterInfo(
                name="Printer_Healthy",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
        ]
        self.spooler.list_printers.return_value = printers

        chosen = resolve_target_printer(self.spooler, "auto", color=False)
        self.assertEqual(chosen, "Printer_Healthy")

        smart = select_smart_printer(self.spooler, "auto", color=False)
        self.assertEqual(smart["printer"], "Printer_Healthy")
        alert_codes = {a["code"] for a in smart["alerts"]}
        self.assertTrue({"paper_out", "no_toner", "paper_jam"}.issubset(alert_codes))

    def test_explicit_printer_override_ignores_auto_routing(self) -> None:
        self.spooler.list_printers.return_value = [
            PrinterInfo(name="HP LaserJet", is_default=True, status=0, is_ready=True),
        ]
        chosen = resolve_target_printer(
            self.spooler, "Custom_Manual_Printer", color=True
        )
        self.assertEqual(chosen, "Custom_Manual_Printer")

        smart = select_smart_printer(self.spooler, "Custom_Manual_Printer", color=True)
        self.assertEqual(smart["printer"], "Custom_Manual_Printer")
        self.assertIn("Manuel", smart["routing_reason"])

    def test_virtual_printers_filtered_when_physical_exists(self) -> None:
        printers = [
            PrinterInfo(
                name="Microsoft Print to PDF",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=True,
            ),
            PrinterInfo(
                name="OneNote (Desktop)",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=True,
            ),
            PrinterInfo(
                name="Brother HL-L2350",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
        ]
        chosen_color = select_idle_printer_from_list(printers, "auto", color=True)
        self.assertEqual(chosen_color, "Brother HL-L2350")

        # Only virtual printers exist -> fallback to virtual
        virtual_only = [printers[0], printers[1]]
        self.assertEqual(
            select_idle_printer_from_list(virtual_only, "auto", color=False),
            "Microsoft Print to PDF",
        )

    def test_no_printers_raises_502(self) -> None:
        self.spooler.list_printers.return_value = []
        self.spooler.select_idle_printer.return_value = None
        with self.assertRaises(HTTPException) as ctx:
            select_smart_printer(self.spooler, "auto", color=True)
        self.assertEqual(ctx.exception.status_code, 502)


class TestSuppliesAlertsIntegration(unittest.TestCase):
    """Tests for SuppliesTracker.get_alerts and smart printer integration."""

    def test_supplies_low_and_empty_turkish_alerts(self) -> None:
        tracker = SuppliesTracker(
            paper_capacity=100,
            toner_mono_capacity=100,
            toner_color_capacity=100,
        )
        # Healthy initially
        self.assertEqual(tracker.get_alerts(), [])

        # Exactly 10% remaining -> low warnings for all three
        tracker.paper_remaining = 10
        tracker.toner_mono_remaining = 10
        tracker.toner_color_remaining = 10
        alerts_10 = tracker.get_alerts()
        codes_10 = {a["code"] for a in alerts_10}
        self.assertEqual(codes_10, {"paper_low", "toner_mono_low", "toner_color_low"})
        for a in alerts_10:
            self.assertEqual(a["severity"], "warning")

        # Empty (0) -> critical alerts
        tracker.paper_remaining = 0
        tracker.toner_mono_remaining = 0
        tracker.toner_color_remaining = 0
        alerts_0 = tracker.get_alerts()
        codes_0 = {a["code"] for a in alerts_0}
        self.assertEqual(
            codes_0, {"paper_empty", "toner_mono_empty", "toner_color_empty"}
        )
        for a in alerts_0:
            self.assertEqual(a["severity"], "critical")

    def test_supplies_alerts_combine_with_hardware_status(self) -> None:
        tracker = SuppliesTracker(paper_capacity=100)
        tracker.paper_remaining = 5  # 5% -> paper_low

        alerts = tracker.get_alerts(
            printer_status_mask=PRINTER_STATUS_DOOR_OPEN | PRINTER_STATUS_TONER_LOW,
            printer_name="HP_LaserJet",
        )
        codes = {a["code"] for a in alerts}
        self.assertIn("paper_low", codes)
        self.assertIn("toner_mono_low", codes)
        self.assertIn("door_open", codes)
        # Redundant hardware toner_low should not duplicate toner_mono_low
        self.assertNotIn("toner_low", codes)
        for a in alerts:
            self.assertEqual(a["printer"], "HP_LaserJet")

    def test_select_smart_printer_combines_supplies_and_hardware_alerts(self) -> None:
        spooler = MagicMock(spec=WindowsSpooler)
        spooler.list_printers.return_value = [
            PrinterInfo(
                name="HP LaserJet M404",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=False,
            ),
            PrinterInfo(
                name="Epson EcoTank Color",
                is_default=False,
                status=PRINTER_STATUS_DOOR_OPEN,
                is_ready=False,
                supports_color=True,
            ),
        ]
        tracker = SuppliesTracker(paper_capacity=100)
        tracker.paper_remaining = 0

        res = select_smart_printer(
            spooler,
            preferred="auto",
            color=False,
            supplies_tracker=tracker,
        )
        self.assertEqual(res["printer"], "HP LaserJet M404")
        codes = {a["code"] for a in res["alerts"]}
        self.assertIn("door_open", codes)
        self.assertIn("paper_empty", codes)


if __name__ == "__main__":
    unittest.main()
