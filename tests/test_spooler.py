"""Unit tests for the ZeroPrint Windows Print Spooler integration module."""

from __future__ import annotations

import io
import unittest
from unittest.mock import MagicMock, call, patch

from fastapi import HTTPException
from pypdf import PdfWriter

from spooler.win_spooler import (
    PRINTER_ATTRIBUTE_WORK_OFFLINE,
    PRINTER_STATUS_OFFLINE,
    PrinterInfo,
    WindowsSpooler,
    resolve_target_printer,
)


class TestWindowsSpooler(unittest.TestCase):
    """Test suite for WindowsSpooler printer enumeration and raw memory printing."""

    def setUp(self) -> None:
        self.spooler = WindowsSpooler()

    @patch("spooler.win_spooler.win32print")
    def test_list_printers_identifies_default_and_status(
        self, mock_win32print: MagicMock
    ) -> None:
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
        mock_win32print.GetPrinter.side_effect = lambda h, level: (
            {"Status": 0} if "Zebra_Thermal" in h else {"Status": 512}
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
    def test_list_printers_marks_work_offline_attribute_as_offline(
        self, mock_win32print: MagicMock
    ) -> None:
        """PRINTER_ATTRIBUTE_WORK_OFFLINE (0x0400) sets PRINTER_STATUS_OFFLINE, is_ready=False, is_online=False."""
        mock_win32print.PRINTER_ENUM_LOCAL = 2
        mock_win32print.PRINTER_ENUM_CONNECTIONS = 4
        mock_win32print.GetDefaultPrinter.return_value = "Offline_USB"
        mock_win32print.EnumPrinters.return_value = [
            {
                "pPrinterName": "Offline_USB",
                "Status": 0,
                "Attributes": PRINTER_ATTRIBUTE_WORK_OFFLINE,
            },
            (2, "desc_dict", "Offline_Via_GetPrinter_Dict", "comment"),
            (2, "desc_tuple", "Offline_Via_GetPrinter_Tuple", "comment"),
            {"pPrinterName": "Online_USB", "Status": 0, "Attributes": 0},
        ]

        mock_win32print.OpenPrinter.side_effect = lambda name: f"h_{name}"

        def fake_get_printer(handle: str, level: int):
            if "Offline_Via_GetPrinter_Dict" in handle:
                return {"Status": 0, "Attributes": PRINTER_ATTRIBUTE_WORK_OFFLINE}
            if "Offline_Via_GetPrinter_Tuple" in handle:
                # PRINTER_INFO_2 tuple: index 13 = Attributes, index 18 = Status
                info = [None] * 21
                info[13] = PRINTER_ATTRIBUTE_WORK_OFFLINE
                info[18] = 0
                return tuple(info)
            return {"Status": 0, "Attributes": 0}

        mock_win32print.GetPrinter.side_effect = fake_get_printer

        printers = self.spooler.list_printers()
        self.assertEqual(len(printers), 4)

        for offline_printer in printers[:3]:
            self.assertFalse(offline_printer.is_ready)
            self.assertFalse(offline_printer.is_online)
            self.assertNotEqual(offline_printer.status & PRINTER_STATUS_OFFLINE, 0)

        online_printer = printers[3]
        self.assertTrue(online_printer.is_ready)
        self.assertTrue(online_printer.is_online)
        self.assertEqual(online_printer.status & PRINTER_STATUS_OFFLINE, 0)

    @patch("spooler.win_spooler.win32print")
    def test_list_printers_graceful_when_get_default_printer_fails(
        self, mock_win32print: MagicMock
    ) -> None:
        """When GetDefaultPrinter raises an OS error, list_printers still returns printers."""
        mock_win32print.PRINTER_ENUM_LOCAL = 2
        mock_win32print.PRINTER_ENUM_CONNECTIONS = 4
        mock_win32print.GetDefaultPrinter.side_effect = RuntimeError(
            "No default printer set"
        )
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
    def test_raw_print_bytes_full_spooler_lifecycle(
        self, mock_win32print: MagicMock
    ) -> None:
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
    def test_raw_print_bytes_accepts_bytearray(
        self, mock_win32print: MagicMock
    ) -> None:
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
        mock_win32print.WritePrinter.side_effect = RuntimeError(
            "Spooler pipe write error"
        )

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
        mock_win32print.StartPagePrinter.side_effect = RuntimeError(
            "Page allocation failed"
        )

        with self.assertRaises(RuntimeError):
            self.spooler.raw_print_bytes(
                printer_name="Laser_Printer",
                job_title="Page_Fail_Job",
                data=b"Valid Data",
            )

        mock_win32print.EndDocPrinter.assert_called_once_with(mock_handle)
        mock_win32print.ClosePrinter.assert_called_once_with(mock_handle)

    @patch("spooler.win_spooler.win32print")
    def test_raw_print_bytes_rejects_empty_payload(
        self, mock_win32print: MagicMock
    ) -> None:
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
    def test_raw_print_bytes_raises_runtime_error_when_win32print_unavailable(
        self,
    ) -> None:
        """raw_print_bytes raises RuntimeError when win32print is missing."""
        with self.assertRaises(RuntimeError) as ctx:
            self.spooler.raw_print_bytes("HP_LaserJet", "Job", b"data")
        self.assertIn("win32print", str(ctx.exception).lower())

    @patch("spooler.win_spooler.ImageWin")
    @patch("spooler.win_spooler.win32ui")
    def test_print_pdf_real_pdf_page_count_matches_start_end_page(
        self, mock_win32ui: MagicMock, mock_imagewin: MagicMock
    ) -> None:
        """print_pdf rasterizes real PDF pages and drives StartPage/EndPage per page."""
        writer = PdfWriter()
        for _ in range(3):
            writer.add_blank_page(width=100, height=100)
        buf = io.BytesIO()
        writer.write(buf)
        pdf_bytes = buf.getvalue()

        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.side_effect = lambda cap: 4961 if cap == 8 else 7016
        mock_dc.GetHandleOutput.return_value = 9999
        mock_win32ui.CreateDC.return_value = mock_dc

        self.spooler.print_pdf(
            printer_name="Office_GDI",
            job_title="Report_Q3",
            pdf_data=pdf_bytes,
            color=False,
            dpi=150,
        )

        mock_win32ui.CreateDC.assert_called_once()
        mock_dc.CreatePrinterDC.assert_called_once_with("Office_GDI")
        mock_dc.StartDoc.assert_called_once_with("Report_Q3")
        self.assertEqual(mock_dc.StartPage.call_count, 3)
        self.assertEqual(mock_dc.EndPage.call_count, 3)
        mock_dc.EndDoc.assert_called_once()
        mock_dc.DeleteDC.assert_called_once()
        mock_dc.AbortDoc.assert_not_called()
        self.assertEqual(mock_imagewin.Dib.return_value.draw.call_count, 3)

    @patch("spooler.win_spooler.ImageWin")
    @patch("spooler.win_spooler.Image")
    @patch("spooler.win_spooler.pymupdf")
    @patch("spooler.win_spooler.win32ui")
    def test_print_pdf_colorspace_grayscale_vs_color(
        self,
        mock_win32ui: MagicMock,
        mock_pymupdf: MagicMock,
        mock_image: MagicMock,
        mock_imagewin: MagicMock,
    ) -> None:
        """print_pdf passes csGRAY for grayscale and csRGB for color."""
        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.return_value = 1000
        mock_win32ui.CreateDC.return_value = mock_dc

        mock_doc = MagicMock()
        mock_page = MagicMock()
        mock_doc.__iter__.return_value = [mock_page]
        mock_pymupdf.open.return_value = mock_doc

        mock_pix = MagicMock(width=100, height=100, samples=b"\x00" * 100)
        mock_page.get_pixmap.return_value = mock_pix
        mock_img = MagicMock(size=(100, 100))
        mock_image.frombytes.return_value = mock_img

        # Test grayscale (color=False)
        self.spooler.print_pdf("P1", "GrayJob", b"%PDF-dummy", color=False, dpi=100)
        mock_page.get_pixmap.assert_called_with(dpi=100, colorspace=mock_pymupdf.csGRAY)
        mock_image.frombytes.assert_called_with("L", (100, 100), mock_pix.samples)

        # Test color (color=True)
        mock_doc.__iter__.return_value = [mock_page]
        self.spooler.print_pdf("P1", "ColorJob", b"%PDF-dummy", color=True, dpi=300)
        mock_page.get_pixmap.assert_called_with(dpi=300, colorspace=mock_pymupdf.csRGB)
        mock_image.frombytes.assert_called_with("RGB", (100, 100), mock_pix.samples)

    @patch("spooler.win_spooler.ImageWin")
    @patch("spooler.win_spooler.Image")
    @patch("spooler.win_spooler.pymupdf")
    @patch("spooler.win_spooler.win32ui")
    def test_print_pdf_abort_doc_on_mid_print_error(
        self,
        mock_win32ui: MagicMock,
        mock_pymupdf: MagicMock,
        mock_image: MagicMock,
        mock_imagewin: MagicMock,
    ) -> None:
        """When an exception occurs during drawing, AbortDoc and DeleteDC must both be called."""
        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.return_value = 1000
        mock_win32ui.CreateDC.return_value = mock_dc

        mock_doc = MagicMock()
        mock_page = MagicMock()
        mock_doc.__iter__.return_value = [mock_page]
        mock_pymupdf.open.return_value = mock_doc

        mock_image.frombytes.return_value = MagicMock(size=(100, 100))

        mock_dib = MagicMock()
        mock_dib.draw.side_effect = RuntimeError("GDI StretchDIBits failed")
        mock_imagewin.Dib.return_value = mock_dib

        with self.assertRaises(RuntimeError) as ctx:
            self.spooler.print_pdf("P1", "FailJob", b"%PDF-dummy")
        self.assertIn("GDI StretchDIBits failed", str(ctx.exception))

        mock_dc.StartDoc.assert_called_once()
        mock_dc.AbortDoc.assert_called_once()
        mock_dc.EndDoc.assert_not_called()
        mock_dc.DeleteDC.assert_called_once()
        mock_doc.close.assert_called_once()

    @patch("spooler.win_spooler.pymupdf")
    @patch("spooler.win_spooler.win32ui")
    def test_print_pdf_delete_dc_called_when_printer_dc_fails(
        self, mock_win32ui: MagicMock, mock_pymupdf: MagicMock
    ) -> None:
        """If CreatePrinterDC fails, DeleteDC is still invoked and AbortDoc is not called."""
        mock_dc = MagicMock()
        mock_dc.CreatePrinterDC.side_effect = RuntimeError("Printer not found")
        mock_win32ui.CreateDC.return_value = mock_dc
        mock_doc = MagicMock()
        mock_pymupdf.open.return_value = mock_doc

        with self.assertRaises(RuntimeError):
            self.spooler.print_pdf("InvalidPrinter", "Job", b"%PDF-dummy")

        mock_dc.DeleteDC.assert_called_once()
        mock_dc.AbortDoc.assert_not_called()
        mock_doc.close.assert_called_once()

    def test_print_pdf_rejects_empty_and_invalid_inputs(self) -> None:
        """print_pdf must validate empty payload, bad types, and blank printer name."""
        # Empty payload
        with self.assertRaises(ValueError):
            self.spooler.print_pdf("Printer", "Job", b"")
        with self.assertRaises(ValueError):
            self.spooler.print_pdf("Printer", "Job", bytearray())
        with self.assertRaises(ValueError):
            self.spooler.print_pdf("Printer", "Job", None)  # type: ignore[arg-type]

        # Non-bytes payload
        with self.assertRaises(TypeError):
            self.spooler.print_pdf("Printer", "Job", "not bytes")  # type: ignore[arg-type]

        # Blank printer name
        with self.assertRaises(ValueError):
            self.spooler.print_pdf("", "Job", b"%PDF-dummy")
        with self.assertRaises(ValueError):
            self.spooler.print_pdf("   ", "Job", b"%PDF-dummy")

    @patch("spooler.win_spooler.win32ui", None)
    def test_print_pdf_raises_when_win32ui_missing(self) -> None:
        """print_pdf raises RuntimeError when win32ui is None."""
        with self.assertRaises(RuntimeError) as ctx:
            self.spooler.print_pdf("Printer", "Job", b"%PDF-dummy")
        self.assertIn("win32ui", str(ctx.exception).lower())

    @patch("spooler.win_spooler.pymupdf", None)
    def test_print_pdf_raises_when_pymupdf_missing(self) -> None:
        """print_pdf raises RuntimeError when pymupdf is None."""
        with self.assertRaises(RuntimeError) as ctx:
            self.spooler.print_pdf("Printer", "Job", b"%PDF-dummy")
        self.assertIn("pymupdf", str(ctx.exception).lower())

    @patch("spooler.win_spooler.Image", None)
    def test_print_pdf_raises_when_pil_missing(self) -> None:
        """print_pdf raises RuntimeError when PIL is None."""
        with self.assertRaises(RuntimeError) as ctx:
            self.spooler.print_pdf("Printer", "Job", b"%PDF-dummy")
        self.assertIn("pil", str(ctx.exception).lower())

    @patch("spooler.win_spooler.ImageWin")
    @patch("spooler.win_spooler.win32ui")
    def test_print_pdf_accepts_bytearray(
        self, mock_win32ui: MagicMock, mock_imagewin: MagicMock
    ) -> None:
        """print_pdf accepts bytearray inputs without error."""
        writer = PdfWriter()
        writer.add_blank_page(width=50, height=50)
        buf = io.BytesIO()
        writer.write(buf)
        data = bytearray(buf.getvalue())

        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.return_value = 1000
        mock_win32ui.CreateDC.return_value = mock_dc

        self.spooler.print_pdf("Printer", "Bytearray Job", data)
        mock_dc.StartDoc.assert_called_once_with("Bytearray Job")
        mock_dc.EndDoc.assert_called_once()
        mock_dc.DeleteDC.assert_called_once()

    @patch("spooler.win_spooler.ImageWin")
    @patch("spooler.win_spooler.win32ui")
    def test_print_pdf_accepts_duplex_parameter(
        self, mock_win32ui: MagicMock, mock_imagewin: MagicMock
    ) -> None:
        """print_pdf accepts optional duplex flag (True/False) and completes GDI lifecycle."""
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        buf = io.BytesIO()
        writer.write(buf)
        pdf_bytes = buf.getvalue()

        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.return_value = 1000
        mock_win32ui.CreateDC.return_value = mock_dc

        self.spooler.print_pdf(
            printer_name="Duplex_Printer",
            job_title="Duplex_Job",
            pdf_data=pdf_bytes,
            color=True,
            dpi=200,
            duplex=True,
        )
        mock_dc.StartDoc.assert_called_once_with("Duplex_Job")
        mock_dc.EndDoc.assert_called_once()
        mock_dc.DeleteDC.assert_called_once()

    @patch.object(WindowsSpooler, "list_printers")
    def test_select_idle_printer_picks_ready_default_printer(
        self, mock_list_printers: MagicMock
    ) -> None:
        """select_idle_printer picks the ready default printer when available."""
        mock_list_printers.return_value = [
            PrinterInfo(name="DeskJet", is_default=True, status=0, is_ready=True),
            PrinterInfo(name="LaserJet", is_default=False, status=0, is_ready=True),
        ]
        chosen = self.spooler.select_idle_printer("auto")
        self.assertEqual(chosen, "DeskJet")

    @patch.object(WindowsSpooler, "list_printers")
    def test_select_idle_printer_skips_busy_default_for_ready_printer(
        self, mock_list_printers: MagicMock
    ) -> None:
        """select_idle_printer skips busy/offline default printer and chooses a ready idle printer."""
        mock_list_printers.return_value = [
            PrinterInfo(
                name="BusyDefault", is_default=True, status=128, is_ready=False
            ),
            PrinterInfo(
                name="ReadySecondary", is_default=False, status=0, is_ready=True
            ),
        ]
        chosen = self.spooler.select_idle_printer()
        self.assertEqual(chosen, "ReadySecondary")

    @patch.object(WindowsSpooler, "list_printers")
    def test_select_idle_printer_manual_override(
        self, mock_list_printers: MagicMock
    ) -> None:
        """select_idle_printer respects manual override without querying spooler list."""
        chosen = self.spooler.select_idle_printer("SpecialPrinter")
        self.assertEqual(chosen, "SpecialPrinter")
        mock_list_printers.assert_not_called()

    @patch.object(WindowsSpooler, "list_printers")
    def test_select_idle_printer_empty_list_returns_none(
        self, mock_list_printers: MagicMock
    ) -> None:
        """select_idle_printer returns None when no printers are available."""
        mock_list_printers.return_value = []
        chosen = self.spooler.select_idle_printer("auto")
        self.assertIsNone(chosen)

    @patch.object(WindowsSpooler, "list_printers")
    def test_select_idle_printer_deprioritizes_virtual_printers(
        self, mock_list_printers: MagicMock
    ) -> None:
        """select_idle_printer skips Microsoft Print to PDF when physical printer exists."""
        mock_list_printers.return_value = [
            PrinterInfo(
                name="Microsoft Print to PDF", is_default=True, status=0, is_ready=True
            ),
            PrinterInfo(name="Canon_TS5300", is_default=False, status=0, is_ready=True),
        ]
        chosen = self.spooler.select_idle_printer("otomatik")
        self.assertEqual(chosen, "Canon_TS5300")

    @patch.object(WindowsSpooler, "list_printers")
    def test_select_idle_printer_supports_dict_items(
        self, mock_list_printers: MagicMock
    ) -> None:
        """select_idle_printer correctly parses dict printer items."""
        mock_list_printers.return_value = [
            {
                "pPrinterName": "OfflinePrinter",
                "is_default": True,
                "status": 128,
                "is_ready": False,
            },
            {"name": "IdlePrinter", "is_default": False, "status": 0, "is_ready": True},
        ]
        chosen = self.spooler.select_idle_printer("")
        self.assertEqual(chosen, "IdlePrinter")

    def test_resolve_target_printer_raises_502_when_no_printers(self) -> None:
        """resolve_target_printer raises HTTPException 502 when no printers found."""
        mock_spooler = MagicMock()
        mock_spooler.list_printers.return_value = []
        mock_spooler.select_idle_printer.return_value = None

        with self.assertRaises(HTTPException) as ctx:
            resolve_target_printer(mock_spooler, "auto")
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertIn("uygun yazici", ctx.exception.detail)

    @patch("spooler.win_spooler.configure_devmode")
    @patch("spooler.win_spooler.win32gui")
    @patch("spooler.win_spooler.win32print")
    def test_apply_devmode_returns_none_and_warns_when_resetdc_fails(
        self,
        mock_win32print: MagicMock,
        mock_win32gui: MagicMock,
        mock_configure_devmode: MagicMock,
    ) -> None:
        """_apply_devmode logs warning and returns None if win32gui.ResetDC fails."""
        mock_devmode = MagicMock()
        mock_win32print.OpenPrinter.return_value = 11
        mock_win32print.GetPrinter.return_value = {"pDevMode": mock_devmode}
        mock_win32gui.ResetDC.return_value = 0

        mock_dc = MagicMock()
        mock_dc.GetHandleOutput.return_value = 12345

        with self.assertLogs("spooler.win_spooler", level="WARNING") as log_ctx:
            result = self.spooler._apply_devmode("Printer", mock_dc)

        self.assertIsNone(result)
        mock_configure_devmode.assert_called_once()
        mock_win32gui.ResetDC.assert_called_once_with(12345, mock_devmode)
        self.assertTrue(any("ResetDC failed" in msg for msg in log_ctx.output))


if __name__ == "__main__":
    unittest.main()
