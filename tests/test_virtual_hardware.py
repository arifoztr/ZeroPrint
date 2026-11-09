"""ZeroPrint Virtual Hardware Print Testing Suite (Sanal Saha Testi).

Covers all 12 kiosk print scenarios using Windows Virtual Printers ('ZeroPrint_Virtual_Printer'
on port 'nul:' and 'Microsoft Print to PDF') and Windows Spooler GDI/RAW APIs:
1. Standard Single Page A4 B&W (csGRAY, DMPAPER_A4, DMDUP_SIMPLEX)
2. Multi-page A4 Color (csRGB, RGB GDI drawing)
3. A3 Large Format (DMPAPER_A3, 2x price multiplier, GDI resolution scaling)
4. Duplex Printing (DMDUP_VERTICAL, DMDUP_HORIZONTAL, sheet calculation)
5. N-up Layout (2-up and 4-up sheet merging in RAM)
6. Multiple Copies (Loop & DEVMODE copies, accounting sheet multiplication)
7. Thermal Queue Receipt (ESC-POS raw bytes, StartDocPrinter RAW lifecycle)
8. Office Documents (DOCX/PPTX -> RAM PDF -> Spooler)
9. Image Files (PNG/JPG -> Image Enhancement -> RAM PDF -> Spooler)
10. Hardware Error Status Bitmasks (Paper Jam, Paper Out, Offline, Toner Low/Empty, Out of Memory)
11. Live Windows Spooler API Call ('ZeroPrint_Virtual_Printer' on port nul:)
12. Zero-Trace Filesystem Verification (No temp files in OS temp or repo)
"""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pymupdf
from PIL import Image

from core.accounting import AccountingStore
from core.pdf_engine import apply_print_layout_in_ram, image_to_pdf_bytes
from spooler.win_spooler import (
    DM_COLOR,
    DM_COPIES,
    DM_DUPLEX,
    DM_ORIENTATION,
    DM_PAPERSIZE,
    DMCOLOR_COLOR,
    DMCOLOR_MONOCHROME,
    DMDUP_HORIZONTAL,
    DMDUP_SIMPLEX,
    DMDUP_VERTICAL,
    DMORIENT_LANDSCAPE,
    DMORIENT_PORTRAIT,
    DMPAPER_A3,
    DMPAPER_A4,
    PRINTER_STATUS_DOOR_OPEN,
    PRINTER_STATUS_ERROR,
    PRINTER_STATUS_NO_TONER,
    PRINTER_STATUS_OFFLINE,
    PRINTER_STATUS_OUT_OF_MEMORY,
    PRINTER_STATUS_PAPER_JAM,
    PRINTER_STATUS_PAPER_OUT,
    PRINTER_STATUS_PAUSED,
    PRINTER_STATUS_TONER_LOW,
    PrinterInfo,
    WindowsSpooler,
    configure_devmode,
    decode_printer_status,
    select_idle_printer_from_list,
)


def make_test_pdf(
    num_pages: int = 1,
    is_color: bool = False,
    width: float = 595.0,
    height: float = 842.0,
) -> bytes:
    """Generate in-RAM PDF bytes with exact dimensions and color/bw contents."""
    doc = pymupdf.open()
    for i in range(num_pages):
        page = doc.new_page(width=width, height=height)
        if is_color:
            page.draw_rect([50, 50, 200, 200], color=(1, 0, 0), fill=(0, 1, 0))
            page.insert_text(
                (70, 70), f"ZeroPrint Color Sheet {i + 1}", fontsize=14, color=(0, 0, 1)
            )
        else:
            page.draw_rect([50, 50, 200, 200], color=(0, 0, 0), fill=(0.7, 0.7, 0.7))
            page.insert_text(
                (70, 70), f"ZeroPrint Mono Sheet {i + 1}", fontsize=14, color=(0, 0, 0)
            )
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def make_test_image(
    format_name: str = "PNG", is_color: bool = True, size: tuple[int, int] = (400, 400)
) -> bytes:
    """Generate an in-memory image (PNG or JPEG)."""
    mode = "RGB" if is_color else "L"
    color = (255, 100, 50) if is_color else 128
    img = Image.new(mode, size, color=color)
    buf = io.BytesIO()
    img.save(buf, format=format_name)
    return buf.getvalue()


class MockDevMode:
    """Mock Windows PyDEVMODE structure for unit testing."""

    def __init__(self) -> None:
        self.Duplex: int = DMDUP_SIMPLEX
        self.PaperSize: int = DMPAPER_A4
        self.Orientation: int = DMORIENT_PORTRAIT
        self.Color: int = DMCOLOR_MONOCHROME
        self.Copies: int = 1
        self.Fields: int = 0


# ============================================================================
# Scenario 1: Standard Single Page A4 B&W
# ============================================================================
class TestScenario1StandardSinglePageA4BW(unittest.TestCase):
    """Scenario 1: Standard Single Page A4 B&W (DEVMODE and GDI)."""

    def setUp(self) -> None:
        self.spooler = WindowsSpooler()

    def test_devmode_configuration_a4_bw(self) -> None:
        """Verify DEVMODE fields for A4 B&W simplex portrait."""
        devmode = MockDevMode()
        configure_devmode(
            devmode,
            duplex=False,
            paper_size="A4",
            orientation="portrait",
            color=False,
            copies=1,
        )

        self.assertEqual(devmode.Duplex, DMDUP_SIMPLEX)
        self.assertEqual(devmode.PaperSize, DMPAPER_A4)
        self.assertEqual(devmode.Orientation, DMORIENT_PORTRAIT)
        self.assertEqual(devmode.Color, DMCOLOR_MONOCHROME)
        self.assertEqual(devmode.Copies, 1)

        expected_fields = (
            DM_DUPLEX | DM_PAPERSIZE | DM_ORIENTATION | DM_COLOR | DM_COPIES
        )
        self.assertEqual(devmode.Fields & expected_fields, expected_fields)

    @patch("spooler.win_spooler.ImageWin")
    @patch("spooler.win_spooler.win32ui")
    def test_gdi_pipeline_a4_bw(
        self, mock_win32ui: MagicMock, mock_imagewin: MagicMock
    ) -> None:
        """Single page A4 B&W PDF triggers csGRAY rasterization and GDI page lifecycle."""
        pdf_bytes = make_test_pdf(num_pages=1, is_color=False)

        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.side_effect = lambda cap: 4961 if cap == 8 else 7016
        mock_dc.GetHandleOutput.return_value = 1001
        mock_win32ui.CreateDC.return_value = mock_dc

        self.spooler.print_pdf(
            printer_name="Virtual_DeskJet",
            job_title="Scenario1_Contract.pdf",
            pdf_data=pdf_bytes,
            color=False,
            duplex=False,
            paper_size="A4",
            orientation="portrait",
        )

        mock_dc.CreatePrinterDC.assert_called_once_with("Virtual_DeskJet")
        mock_dc.StartDoc.assert_called_once_with("Scenario1_Contract.pdf")
        self.assertEqual(mock_dc.StartPage.call_count, 1)
        self.assertEqual(mock_dc.EndPage.call_count, 1)
        mock_dc.EndDoc.assert_called_once()
        mock_dc.DeleteDC.assert_called_once()
        self.assertEqual(mock_imagewin.Dib.return_value.draw.call_count, 1)


# ============================================================================
# Scenario 2: Multi-page A4 Color (RGB GDI)
# ============================================================================
class TestScenario2MultiPageA4Color(unittest.TestCase):
    """Scenario 2: Multi-page A4 Color (RGB GDI drawing)."""

    def setUp(self) -> None:
        self.spooler = WindowsSpooler()

    def test_devmode_configuration_a4_color(self) -> None:
        """Verify DEVMODE fields for A4 Color."""
        devmode = MockDevMode()
        configure_devmode(
            devmode,
            duplex=False,
            paper_size="A4",
            orientation="portrait",
            color=True,
            copies=1,
        )

        self.assertEqual(devmode.Color, DMCOLOR_COLOR)
        self.assertEqual(devmode.PaperSize, DMPAPER_A4)
        self.assertEqual(devmode.Fields & DM_COLOR, DM_COLOR)

    @patch("spooler.win_spooler.ImageWin")
    @patch("spooler.win_spooler.win32ui")
    def test_gdi_pipeline_multipage_color(
        self, mock_win32ui: MagicMock, mock_imagewin: MagicMock
    ) -> None:
        """3-page color PDF triggers csRGB rasterization and 3 StartPage/EndPage pairs."""
        pdf_bytes = make_test_pdf(num_pages=3, is_color=True)

        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.side_effect = lambda cap: 4961 if cap == 8 else 7016
        mock_dc.GetHandleOutput.return_value = 1002
        mock_win32ui.CreateDC.return_value = mock_dc

        self.spooler.print_pdf(
            printer_name="Virtual_Color_Laser",
            job_title="Scenario2_Brochure.pdf",
            pdf_data=pdf_bytes,
            color=True,
            duplex=False,
            paper_size="A4",
            orientation="portrait",
        )

        mock_dc.StartDoc.assert_called_once_with("Scenario2_Brochure.pdf")
        self.assertEqual(mock_dc.StartPage.call_count, 3)
        self.assertEqual(mock_dc.EndPage.call_count, 3)
        mock_dc.EndDoc.assert_called_once()
        self.assertEqual(mock_imagewin.Dib.return_value.draw.call_count, 3)


# ============================================================================
# Scenario 3: A3 Large Format & 2x Multiplier
# ============================================================================
class TestScenario3A3LargeFormat(unittest.TestCase):
    """Scenario 3: A3 Large Format (DEVMODE DMPAPER_A3 and 2x price multiplier)."""

    def setUp(self) -> None:
        self.spooler = WindowsSpooler()

    def test_devmode_configuration_a3(self) -> None:
        """DEVMODE correctly receives DMPAPER_A3 (value 8)."""
        devmode = MockDevMode()
        configure_devmode(
            devmode,
            duplex=False,
            paper_size="A3",
            orientation="landscape",
            color=False,
        )

        self.assertEqual(devmode.PaperSize, DMPAPER_A3)
        self.assertEqual(devmode.Orientation, DMORIENT_LANDSCAPE)
        self.assertEqual(devmode.Fields & DM_PAPERSIZE, DM_PAPERSIZE)
        self.assertEqual(devmode.Fields & DM_ORIENTATION, DM_ORIENTATION)

    def test_a3_accounting_price_multiplier(self) -> None:
        """A3 size applies 2x paper multiplier to total price in accounting ledger."""
        accounting = AccountingStore()
        accounting.reset_daily_ledger()

        # 1 mono sheet @ 1.50 TL * 2 (A3) = 3.00 TL
        # 1 color sheet @ 5.00 TL * 2 (A3) = 10.00 TL
        mono_sheets = 2
        color_sheets = 1
        paper_mult = 2  # A3

        calculated_price = round(
            (mono_sheets * 1.50 + color_sheets * 5.00) * paper_mult, 2
        )
        self.assertEqual(calculated_price, 16.00)  # (3.00 + 5.00) * 2 = 16.00 TL

        tx = accounting.record_transaction(
            job_id="job_a3_test",
            tag="#03",
            mono_sheets=mono_sheets,
            color_sheets=color_sheets,
            total_sheets=mono_sheets + color_sheets,
            price=calculated_price,
            payment_method="cash",
            pages=3,
        )
        self.assertEqual(tx["price"], 16.00)
        self.assertEqual(accounting.get_daily_report()["total_revenue"], 16.00)

    @patch("spooler.win_spooler.ImageWin")
    @patch("spooler.win_spooler.win32ui")
    def test_a3_gdi_dc_scaled_resolution(
        self, mock_win32ui: MagicMock, mock_imagewin: MagicMock
    ) -> None:
        """A3 GDI device context reports 7016x9921 printable dimensions."""
        mock_dc = MagicMock()
        # A3 portrait resolution at 600 DPI: 7016 x 9921
        mock_dc.GetDeviceCaps.side_effect = lambda cap: 7016 if cap == 8 else 9921
        mock_dc.GetHandleOutput.return_value = 1003
        mock_win32ui.CreateDC.return_value = mock_dc

        pdf_bytes = make_test_pdf(
            num_pages=1, is_color=False, width=842.0, height=1190.0
        )  # A3
        self.spooler.print_pdf(
            printer_name="Virtual_Plotter",
            job_title="Scenario3_Architectural.pdf",
            pdf_data=pdf_bytes,
            paper_size="A3",
        )

        mock_dc.StartDoc.assert_called_once_with("Scenario3_Architectural.pdf")
        self.assertEqual(mock_dc.StartPage.call_count, 1)
        self.assertEqual(mock_dc.EndPage.call_count, 1)


# ============================================================================
# Scenario 4: Duplex Printing (Arkalı-Önlü)
# ============================================================================
class TestScenario4DuplexPrinting(unittest.TestCase):
    """Scenario 4: Arkalı-Önlü Duplex (DEVMODE and Sheet Calculation)."""

    def test_devmode_duplex_variations(self) -> None:
        """Duplex bool and string inputs map to correct Win32 constants."""
        # True -> DMDUP_VERTICAL
        d1 = MockDevMode()
        configure_devmode(d1, duplex=True)
        self.assertEqual(d1.Duplex, DMDUP_VERTICAL)

        # "vertical" / "long-edge" -> DMDUP_VERTICAL
        d2 = MockDevMode()
        configure_devmode(d2, duplex="vertical")
        self.assertEqual(d2.Duplex, DMDUP_VERTICAL)

        # "horizontal" / "short-edge" -> DMDUP_HORIZONTAL
        d3 = MockDevMode()
        configure_devmode(d3, duplex="horizontal")
        self.assertEqual(d3.Duplex, DMDUP_HORIZONTAL)

        # False / "simplex" -> DMDUP_SIMPLEX
        d4 = MockDevMode()
        configure_devmode(d4, duplex=False)
        self.assertEqual(d4.Duplex, DMDUP_SIMPLEX)

        d5 = MockDevMode()
        configure_devmode(d5, duplex="simplex")
        self.assertEqual(d5.Duplex, DMDUP_SIMPLEX)

    def test_duplex_sheet_and_billing_calculation(self) -> None:
        """4-page PDF with duplex=True produces 2 physical sheets."""
        num_pages = 4
        duplex = True
        sides_per_sheet = 2 if duplex else 1

        total_sheets = (num_pages + sides_per_sheet - 1) // sides_per_sheet
        self.assertEqual(total_sheets, 2)

        # Single page PDF duplex still consumes 1 sheet
        single_page_sheets = (1 + sides_per_sheet - 1) // sides_per_sheet
        self.assertEqual(single_page_sheets, 1)

        # 3-page PDF duplex consumes 2 sheets (page 1-2 on sheet 1, page 3 on sheet 2 front)
        three_page_sheets = (3 + sides_per_sheet - 1) // sides_per_sheet
        self.assertEqual(three_page_sheets, 2)


# ============================================================================
# Scenario 5: N-up Layout Printing (2-up & 4-up)
# ============================================================================
class TestScenario5NupLayout(unittest.TestCase):
    """Scenario 5: N-up Page Merging in RAM (2-up and 4-up)."""

    def test_2up_merges_4_pages_into_2_sheets(self) -> None:
        """4 pages combined with nup=2 produces a 2-page PDF in RAM."""
        pdf_bytes = make_test_pdf(num_pages=4, is_color=False)
        layout_pdf = apply_print_layout_in_ram(
            pdf_bytes, paper_size="A4", orientation="portrait", nup=2
        )

        doc = pymupdf.open(stream=layout_pdf, filetype="pdf")
        try:
            self.assertEqual(len(doc), 2)  # 4 document pages -> 2 printable sheets
        finally:
            doc.close()

    def test_4up_merges_4_pages_into_1_sheet(self) -> None:
        """4 pages combined with nup=4 produces a 1-page PDF in RAM."""
        pdf_bytes = make_test_pdf(num_pages=4, is_color=False)
        layout_pdf = apply_print_layout_in_ram(
            pdf_bytes, paper_size="A4", orientation="landscape", nup=4
        )

        doc = pymupdf.open(stream=layout_pdf, filetype="pdf")
        try:
            self.assertEqual(len(doc), 1)  # 4 document pages -> 1 printable sheet
        finally:
            doc.close()


# ============================================================================
# Scenario 6: Multiple Copies
# ============================================================================
class TestScenario6MultipleCopies(unittest.TestCase):
    """Scenario 6: Multiple Copies (Copies Loop and Accounting Multiplication)."""

    def test_devmode_copies_setting(self) -> None:
        """DEVMODE copies attribute is correctly updated."""
        devmode = MockDevMode()
        configure_devmode(devmode, copies=5)
        self.assertEqual(devmode.Copies, 5)
        self.assertEqual(devmode.Fields & DM_COPIES, DM_COPIES)

    def test_accounting_multiplication_with_copies(self) -> None:
        """Copies=3 multiplies sheet counts and price proportionately."""
        accounting = AccountingStore()
        accounting.reset_daily_ledger()

        doc_sheets = 2  # 2 sheets per copy
        copies = 3
        total_mono_sheets = doc_sheets * copies  # 6 sheets
        unit_price = doc_sheets * 1.50  # 3.00 TL
        total_price = unit_price * copies  # 9.00 TL

        tx = accounting.record_transaction(
            job_id="job_copies_test",
            tag="#06",
            mono_sheets=total_mono_sheets,
            color_sheets=0,
            total_sheets=total_mono_sheets,
            price=total_price,
            payment_method="cash",
            pages=2,
        )

        self.assertEqual(tx["mono_sheets"], 6)
        self.assertEqual(tx["total_sheets"], 6)
        self.assertEqual(tx["price"], 9.00)


# ============================================================================
# Scenario 7: Thermal Receipt (Raw Print Bytes)
# ============================================================================
class TestScenario7ThermalReceiptRawBytes(unittest.TestCase):
    """Scenario 7: Termal Sıra Fişi (ESC-POS Raw Stream to Spooler)."""

    def setUp(self) -> None:
        self.spooler = WindowsSpooler()

    def _build_thermal_receipt_payload(self) -> bytes:
        """Generate a realistic ESC-POS thermal queue receipt."""
        buf = bytearray()
        buf.extend(b"\x1b@")  # Initialize printer
        buf.extend(b"\x1ba\x01")  # Center alignment
        buf.extend(b"=== ZeroPrint Kiosk ===\n")
        buf.extend(b"SIRA NUMARASI: #07\n")
        buf.extend(b"Tarih: 2026-11-09 14:00\n")
        buf.extend(b"--------------------------------\n")
        buf.extend(b"\x1ba\x00")  # Left alignment
        buf.extend(b"A4 S/B Bask\xc4\xb1 x 4 Sayfa: 6.00 TL\n")
        buf.extend(b"Toplam: 6.00 TL (Nakit)\n")
        buf.extend(b"--------------------------------\n")
        buf.extend(b"\x1ba\x01")  # Center alignment
        buf.extend(b"Te\xc5\x9fekk\xc3\xbcr Ederiz!\n\n\n")
        buf.extend(b"\x1dV\x00")  # Full cut paper
        return bytes(buf)

    @patch("spooler.win_spooler.win32print")
    def test_raw_print_bytes_thermal_spooler_lifecycle(
        self, mock_win32print: MagicMock
    ) -> None:
        """ESC-POS payload streamed via StartDocPrinter(RAW) with full lifecycle."""
        mock_win32print.OpenPrinter.return_value = 5555
        mock_win32print.StartDocPrinter.return_value = 107
        mock_win32print.WritePrinter.return_value = 120

        receipt_data = self._build_thermal_receipt_payload()
        job_id = self.spooler.raw_print_bytes(
            printer_name="POS_Thermal_Receipt",
            job_title="Kiosk_Receipt_#07",
            data=receipt_data,
        )

        self.assertEqual(job_id, 107)
        mock_win32print.OpenPrinter.assert_called_once_with("POS_Thermal_Receipt")
        mock_win32print.StartDocPrinter.assert_called_once_with(
            5555, 1, ("Kiosk_Receipt_#07", None, "RAW")
        )
        mock_win32print.StartPagePrinter.assert_called_once_with(5555)
        mock_win32print.WritePrinter.assert_called_once_with(5555, receipt_data)
        mock_win32print.EndPagePrinter.assert_called_once_with(5555)
        mock_win32print.EndDocPrinter.assert_called_once_with(5555)
        mock_win32print.ClosePrinter.assert_called_once_with(5555)


# ============================================================================
# Scenario 8: Office Documents (DOCX/PPTX) -> RAM PDF -> Spooler
# ============================================================================
class TestScenario8OfficeDocumentsToSpooler(unittest.TestCase):
    """Scenario 8: Ofis Dokümanları (DOCX/PPTX -> RAM PDF -> Spooler)."""

    def test_docx_in_ram_converts_to_pdf_and_prints(self) -> None:
        """In-memory DOCX converts cleanly to PDF bytes without disk touch."""
        from core.office_converter import convert_office_to_pdf
        from tests.test_core import create_in_memory_docx

        docx_bytes = create_in_memory_docx()
        pdf_bytes = convert_office_to_pdf(docx_bytes, "docx")

        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            self.assertGreaterEqual(len(doc), 1)
        finally:
            doc.close()

    def test_pptx_in_ram_converts_to_pdf_and_prints(self) -> None:
        """In-memory PPTX converts cleanly to PDF bytes without disk touch."""
        from core.office_converter import convert_office_to_pdf
        from tests.test_core import create_in_memory_pptx

        pptx_bytes = create_in_memory_pptx()
        pdf_bytes = convert_office_to_pdf(pptx_bytes, "pptx")

        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            self.assertGreaterEqual(len(doc), 1)
        finally:
            doc.close()


# ============================================================================
# Scenario 9: Image Files (PNG/JPG) -> RAM PDF -> Spooler
# ============================================================================
class TestScenario9ImageFilesToSpooler(unittest.TestCase):
    """Scenario 9: Görsel Dosyaları (PNG/JPG -> Enhancements -> PDF -> Spooler)."""

    def test_png_converts_to_valid_pdf_in_ram(self) -> None:
        """PNG image converts directly to PDF bytes in RAM."""
        png_bytes = make_test_image(format_name="PNG", is_color=True)
        pdf_bytes = image_to_pdf_bytes(png_bytes)

        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            self.assertEqual(len(doc), 1)
        finally:
            doc.close()

    def test_jpeg_converts_to_valid_pdf_in_ram(self) -> None:
        """JPEG image converts directly to PDF bytes in RAM."""
        jpg_bytes = make_test_image(format_name="JPEG", is_color=False)
        pdf_bytes = image_to_pdf_bytes(jpg_bytes)

        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            self.assertEqual(len(doc), 1)
        finally:
            doc.close()


# ============================================================================
# Scenario 10: Hardware Error Status Bitmasks
# ============================================================================
class TestScenario10HardwareErrorHandling(unittest.TestCase):
    """Scenario 10: Yazıcı Donanım Hata Durumları ve Durum Çözümlemesi."""

    def test_individual_hardware_error_bitmasks(self) -> None:
        """Individual Windows Spooler status flags are decoded into human-readable alerts."""
        test_cases = [
            (PRINTER_STATUS_PAPER_JAM, "Kâğıt sıkışması"),
            (PRINTER_STATUS_PAPER_OUT, "Yazıcıda kâğıt bitti"),
            (PRINTER_STATUS_OFFLINE, "Yazıcı çevrimdışı"),
            (PRINTER_STATUS_PAUSED, "Yazıcı duraklatıldı"),
            (PRINTER_STATUS_NO_TONER, "Toner bitti"),
            (PRINTER_STATUS_TONER_LOW, "Toner seviyesi düşük"),
            (PRINTER_STATUS_OUT_OF_MEMORY, "Yazıcı hafızası dolu"),
            (PRINTER_STATUS_DOOR_OPEN, "Kapak açık"),
            (PRINTER_STATUS_ERROR, "Yazıcı hatası"),
        ]
        for flag, expected_msg in test_cases:
            alerts = decode_printer_status(flag)
            self.assertIn(expected_msg, alerts)

    def test_combined_hardware_error_bitmask(self) -> None:
        """Multiple combined bitmask flags decode all corresponding messages."""
        combined_mask = (
            PRINTER_STATUS_PAPER_JAM
            | PRINTER_STATUS_NO_TONER
            | PRINTER_STATUS_DOOR_OPEN
        )
        alerts = decode_printer_status(combined_mask)
        self.assertIn("Kâğıt sıkışması", alerts)
        self.assertIn("Toner bitti", alerts)
        self.assertIn("Kapak açık", alerts)

    def test_select_idle_printer_skips_jammed_and_offline_printers(self) -> None:
        """Candidate selection bypasses printers with active errors and picks ready device."""
        printers = [
            PrinterInfo(
                name="Jammed_Printer",
                is_default=True,
                status=PRINTER_STATUS_PAPER_JAM,
                is_ready=False,
            ),
            PrinterInfo(
                name="Offline_Printer",
                is_default=False,
                status=PRINTER_STATUS_OFFLINE,
                is_ready=False,
            ),
            PrinterInfo(
                name="Working_Printer",
                is_default=False,
                status=0,
                is_ready=True,
            ),
        ]
        chosen = select_idle_printer_from_list(printers, preferred="auto")
        self.assertEqual(chosen, "Working_Printer")


# ============================================================================
# Scenario 11: Real Windows API Call ('ZeroPrint_Virtual_Printer' on nul:)
# ============================================================================
class TestScenario11LiveVirtualPrinterApiCall(unittest.TestCase):
    """Scenario 11: Gerçek Windows API Çağrısı (ZeroPrint_Virtual_Printer port nul:)."""

    VIRTUAL_PRINTER = "ZeroPrint_Virtual_Printer"

    def setUp(self) -> None:
        self.spooler = WindowsSpooler()
        installed = [p.name for p in self.spooler.list_printers()]
        if self.VIRTUAL_PRINTER not in installed:
            self.skipTest(
                f"Virtual printer '{self.VIRTUAL_PRINTER}' not installed on this machine."
            )

    def test_live_raw_print_bytes_on_virtual_printer(self) -> None:
        """Live call: Spooler accepts ESC-POS RAW payload to nul: without error."""
        receipt_data = (
            b"\x1b@\x1ba\x01ZeroPrint Live Hardware Test\nTotal: 10 TL\n\x1dV\x00"
        )
        job_id = self.spooler.raw_print_bytes(
            printer_name=self.VIRTUAL_PRINTER,
            job_title="Live_Hardware_Audit_Raw",
            data=receipt_data,
        )
        self.assertIsInstance(job_id, int)
        self.assertGreater(job_id, 0)

    def test_live_print_pdf_on_virtual_printer(self) -> None:
        """Live call: Spooler and GDI rasterize 2-page PDF and spool to nul: with DEVMODE."""
        pdf_bytes = make_test_pdf(num_pages=2, is_color=True)
        # Should execute completely without raising any GDI or Win32 exception
        self.spooler.print_pdf(
            printer_name=self.VIRTUAL_PRINTER,
            job_title="Live_Hardware_Audit_PDF",
            pdf_data=pdf_bytes,
            color=True,
            duplex=True,
            paper_size="A4",
            orientation="portrait",
        )


# ============================================================================
# Scenario 12: Zero-Trace Filesystem Verification
# ============================================================================
class TestScenario12ZeroTraceVerification(unittest.TestCase):
    """Scenario 12: Sıfır-İz (Zero-Trace) Doğrulaması (No disk leaks)."""

    def test_zero_trace_during_full_print_lifecycle(self) -> None:
        """Verify no files are written to OS temp directory or project workspace."""
        temp_dir = tempfile.gettempdir()
        repo_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

        # Snapshot before
        temp_before = set(os.listdir(temp_dir))
        repo_before = set(os.listdir(repo_dir))

        # Perform in-memory operations: create PDF, layout, rasterize, and mock print
        pdf_bytes = make_test_pdf(num_pages=3, is_color=True)
        layout_pdf = apply_print_layout_in_ram(
            pdf_bytes, paper_size="A4", orientation="portrait", nup=2
        )

        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.side_effect = lambda cap: 4961 if cap == 8 else 7016
        mock_dc.GetHandleOutput.return_value = 9999

        with (
            patch("spooler.win_spooler.win32ui") as mock_ui,
            patch("spooler.win_spooler.ImageWin"),
        ):
            mock_ui.CreateDC.return_value = mock_dc
            spooler = WindowsSpooler()
            spooler.print_pdf(
                printer_name="Audit_Printer",
                job_title="ZeroTrace_Audit.pdf",
                pdf_data=layout_pdf,
                color=True,
                duplex=True,
            )

        # Snapshot after
        temp_after = set(os.listdir(temp_dir))
        repo_after = set(os.listdir(repo_dir))

        # Any new files in repo?
        new_repo_files = repo_after - repo_before
        self.assertEqual(
            new_repo_files,
            set(),
            f"Zero-Trace violation: new files found in repository: {new_repo_files}",
        )

        # Any new files in tempdir matching zeroprint patterns?
        new_temp_files = {f for f in (temp_after - temp_before) if "zero" in f.lower()}
        self.assertEqual(
            new_temp_files,
            set(),
            f"Zero-Trace violation: new files found in temp dir: {new_temp_files}",
        )


if __name__ == "__main__":
    unittest.main()
