"""Unit tests for the ZeroPrint Windows Print Spooler integration module."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, call, patch

from spooler.win_spooler import PrinterInfo, WindowsSpooler


class TestWindowsSpooler(unittest.TestCase):
    """Test suite for WindowsSpooler printer enumeration and raw memory printing."""

    def setUp(self) -> None:
        self.spooler = WindowsSpooler()

    @patch("spooler.win_spooler.win32print")
    def test_list_printers_identifies_default_and_status(self, mock_win32print: MagicMock) -> None:
        """list_printers should correctly identify default printer and operational statuses."""
        mock_win32print.PRINTER_ENUM_LOCAL = 2
        mock_win32print.PRINTER_ENUM_CONNECTIONS = 4
        mock_win32print.GetDefaultPrinter.return_value = "HP_LaserJet"
        mock_win32print.EnumPrinters.return_value = [
            {"pPrinterName": "HP_LaserJet", "Status": 0},
            {"pPrinterName": "Canon_TS5300", "Status": 128},  # Offline
            {"pPrinterName": "Epson_L3150", "Status": 0},
        ]

        printers = self.spooler.list_printers()

        # EnumPrinters should have been invoked with bitwise OR of local and connections flags
        mock_win32print.EnumPrinters.assert_called_once_with(6)
        self.assertEqual(len(printers), 3)

        # Verify HP_LaserJet (Default, Status 0 -> is_ready True)
        hp = printers[0]
        self.assertEqual(hp.name, "HP_LaserJet")
        self.assertTrue(hp.is_default)
        self.assertEqual(hp.status, 0)
        self.assertTrue(hp.is_ready)

        # Verify Canon_TS5300 (Non-default, Status 128 -> is_ready False)
        canon = printers[1]
        self.assertEqual(canon.name, "Canon_TS5300")
        self.assertFalse(canon.is_default)
        self.assertEqual(canon.status, 128)
        self.assertFalse(canon.is_ready)

        # Verify Epson_L3150 (Non-default, Status 0 -> is_ready True)
        epson = printers[2]
        self.assertEqual(epson.name, "Epson_L3150")
        self.assertFalse(epson.is_default)
        self.assertEqual(epson.status, 0)
        self.assertTrue(epson.is_ready)

    @patch("spooler.win_spooler.win32print")
    def test_list_printers_level1_tuple_fallback_to_get_printer(
        self, mock_win32print: MagicMock
    ) -> None:
        """list_printers with Level 1 tuples queries live status via GetPrinter."""
        mock_win32print.PRINTER_ENUM_LOCAL = 2
        mock_win32print.PRINTER_ENUM_CONNECTIONS = 4
        mock_win32print.GetDefaultPrinter.return_value = "Zebra_Thermal"
        mock_win32print.EnumPrinters.return_value = [
            (2, "desc1", "Zebra_Thermal", "comment1"),
            (4, "desc2", "Network_Copier", "comment2"),
        ]

        # Mock OpenPrinter, GetPrinter, and ClosePrinter for live status discovery
        mock_win32print.OpenPrinter.side_effect = lambda name: f"handle_{name}"
        mock_win32print.GetPrinter.side_effect = (
            lambda h, level: {"Status": 0} if "Zebra_Thermal" in h else {"Status": 512}
        )

        printers = self.spooler.list_printers()

        self.assertEqual(len(printers), 2)
        zebra = printers[0]
        self.assertEqual(zebra.name, "Zebra_Thermal")
        self.assertTrue(zebra.is_default)
        self.assertEqual(zebra.status, 0)
        self.assertTrue(zebra.is_ready)

        copier = printers[1]
        self.assertEqual(copier.name, "Network_Copier")
        self.assertFalse(copier.is_default)
        self.assertEqual(copier.status, 512)
        self.assertFalse(copier.is_ready)

        # Ensure handles were safely closed
        mock_win32print.ClosePrinter.assert_has_calls(
            [call("handle_Zebra_Thermal"), call("handle_Network_Copier")],
            any_order=True,
        )

    @patch("spooler.win_spooler.win32print")
    def test_list_printers_graceful_when_get_default_printer_fails(
        self, mock_win32print: MagicMock
    ) -> None:
        """When GetDefaultPrinter raises an OS error, list_printers still returns printers."""
        mock_win32print.PRINTER_ENUM_LOCAL = 2
        mock_win32print.PRINTER_ENUM_CONNECTIONS = 4
        mock_win32print.GetDefaultPrinter.side_effect = RuntimeError("No default printer set")
        mock_win32print.EnumPrinters.return_value = [
            {"pPrinterName": "Generic_Text", "Status": 0}
        ]

        printers = self.spooler.list_printers()
        self.assertEqual(len(printers), 1)
        self.assertEqual(printers[0].name, "Generic_Text")
        self.assertFalse(printers[0].is_default)
        self.assertTrue(printers[0].is_ready)

    @patch("spooler.win_spooler.win32print")
    def test_list_printers_graceful_when_enum_printers_fails(
        self, mock_win32print: MagicMock
    ) -> None:
        """When EnumPrinters raises an exception, list_printers returns an empty list."""
        mock_win32print.PRINTER_ENUM_LOCAL = 2
        mock_win32print.PRINTER_ENUM_CONNECTIONS = 4
        mock_win32print.EnumPrinters.side_effect = OSError("Spooler service is stopped")

        printers = self.spooler.list_printers()
        self.assertEqual(printers, [])

    @patch("spooler.win_spooler.win32print", None)
    def test_list_printers_when_win32print_unavailable(self) -> None:
        """When win32print is None (e.g. non-Windows platform), returns empty list without crashing."""
        printers = self.spooler.list_printers()
        self.assertEqual(printers, [])

    @patch("spooler.win_spooler.win32print")
    def test_raw_print_bytes_full_spooler_lifecycle(self, mock_win32print: MagicMock) -> None:
        """raw_print_bytes must invoke Win32 spooler sequence and return job ID without disk I/O."""
        mock_handle = 12345
        mock_win32print.OpenPrinter.return_value = mock_handle
        mock_win32print.StartDocPrinter.return_value = 88
        mock_win32print.StartPagePrinter.return_value = None
        mock_win32print.WritePrinter.return_value = 24
        mock_win32print.EndPagePrinter.return_value = None
        mock_win32print.EndDocPrinter.return_value = None
        mock_win32print.ClosePrinter.return_value = None

        payload = b"\x1b@Invoice Header\nItem 1: $10.00\n\x1dV\x00"
        job_id = self.spooler.raw_print_bytes(
            printer_name="POS_Thermal_58",
            job_title="Receipt_#1001",
            data=payload,
        )

        self.assertEqual(job_id, 88)

        # Verify call order and exact parameters
        mock_win32print.OpenPrinter.assert_called_once_with("POS_Thermal_58")
        mock_win32print.StartDocPrinter.assert_called_once_with(
            mock_handle, 1, ("Receipt_#1001", None, "RAW")
        )
        mock_win32print.StartPagePrinter.assert_called_once_with(mock_handle)
        mock_win32print.WritePrinter.assert_called_once_with(mock_handle, payload)
        mock_win32print.EndPagePrinter.assert_called_once_with(mock_handle)
        mock_win32print.EndDocPrinter.assert_called_once_with(mock_handle)
        mock_win32print.ClosePrinter.assert_called_once_with(mock_handle)

    @patch("spooler.win_spooler.win32print")
    def test_raw_print_bytes_accepts_bytearray(self, mock_win32print: MagicMock) -> None:
        """raw_print_bytes supports bytearray payloads directly from RAM."""
        mock_handle = 54321
        mock_win32print.OpenPrinter.return_value = mock_handle
        mock_win32print.StartDocPrinter.return_value = 42

        payload = bytearray(b"\x00\x01\x02RAW_STREAM")
        job_id = self.spooler.raw_print_bytes(
            printer_name="Office_Printer",
            job_title="Direct_Stream",
            data=payload,
        )

        self.assertEqual(job_id, 42)
        mock_win32print.WritePrinter.assert_called_once_with(mock_handle, payload)
        mock_win32print.ClosePrinter.assert_called_once_with(mock_handle)

    @patch("spooler.win_spooler.win32print")
    def test_raw_print_bytes_mid_stream_error_ensures_close_printer(
        self, mock_win32print: MagicMock
    ) -> None:
        """ClosePrinter must always be called in a finally block even if WritePrinter fails."""
        mock_handle = 9999
        mock_win32print.OpenPrinter.return_value = mock_handle
        mock_win32print.StartDocPrinter.return_value = 10
        mock_win32print.StartPagePrinter.return_value = None
        mock_win32print.WritePrinter.side_effect = RuntimeError("Spooler pipe write error")

        payload = b"TestData"

        with self.assertRaises(RuntimeError) as ctx:
            self.spooler.raw_print_bytes(
                printer_name="POS_Thermal",
                job_title="Failed_Job",
                data=payload,
            )

        self.assertIn("Spooler pipe write error", str(ctx.exception))

        # Lifecycle cleanup checks: EndPage, EndDoc, and ClosePrinter must have executed
        mock_win32print.EndPagePrinter.assert_called_once_with(mock_handle)
        mock_win32print.EndDocPrinter.assert_called_once_with(mock_handle)
        mock_win32print.ClosePrinter.assert_called_once_with(mock_handle)

    @patch("spooler.win_spooler.win32print")
    def test_raw_print_bytes_start_page_error_ensures_close_printer(
        self, mock_win32print: MagicMock
    ) -> None:
        """ClosePrinter and EndDocPrinter must be called if StartPagePrinter fails."""
        mock_handle = 8888
        mock_win32print.OpenPrinter.return_value = mock_handle
        mock_win32print.StartDocPrinter.return_value = 11
        mock_win32print.StartPagePrinter.side_effect = RuntimeError("Page allocation failed")

        with self.assertRaises(RuntimeError):
            self.spooler.raw_print_bytes(
                printer_name="Laser_Printer",
                job_title="Page_Fail_Job",
                data=b"Valid Data",
            )

        mock_win32print.EndDocPrinter.assert_called_once_with(mock_handle)
        mock_win32print.ClosePrinter.assert_called_once_with(mock_handle)

    @patch("spooler.win_spooler.win32print")
    def test_raw_print_bytes_rejects_empty_payload(self, mock_win32print: MagicMock) -> None:
        """raw_print_bytes must raise ValueError on empty bytes or bytearray without opening printer."""
        # Empty bytes
        with self.assertRaises(ValueError) as ctx:
            self.spooler.raw_print_bytes("HP_LaserJet", "Empty Job", b"")
        self.assertIn("empty", str(ctx.exception).lower())

        # Empty bytearray
        with self.assertRaises(ValueError):
            self.spooler.raw_print_bytes("HP_LaserJet", "Empty Job", bytearray())

        # None payload
        with self.assertRaises(ValueError):
            self.spooler.raw_print_bytes("HP_LaserJet", "None Job", None)  # type: ignore[arg-type]

        # Ensure OpenPrinter was never called
        mock_win32print.OpenPrinter.assert_not_called()

    @patch("spooler.win_spooler.win32print")
    def test_raw_print_bytes_validates_inputs(self, mock_win32print: MagicMock) -> None:
        """raw_print_bytes must validate printer_name and data type."""
        # Blank printer name
        with self.assertRaises(ValueError):
            self.spooler.raw_print_bytes("", "Job", b"payload")

        with self.assertRaises(ValueError):
            self.spooler.raw_print_bytes("   ", "Job", b"payload")

        # Non-bytes payload (e.g. str)
        with self.assertRaises(TypeError):
            self.spooler.raw_print_bytes("HP_LaserJet", "Job", "not bytes")  # type: ignore[arg-type]

        mock_win32print.OpenPrinter.assert_not_called()

    @patch("spooler.win_spooler.win32print", None)
    def test_raw_print_bytes_raises_runtime_error_when_win32print_unavailable(self) -> None:
        """raw_print_bytes raises RuntimeError when win32print is missing."""
        with self.assertRaises(RuntimeError) as ctx:
            self.spooler.raw_print_bytes("HP_LaserJet", "Job", b"data")
        self.assertIn("win32print", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
