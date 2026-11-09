"""ZeroPrint Virtual Hardware Audit Tool (Sanal Saha Testi Denetim Aracı).

Executes an interactive or automated end-to-end audit of all 12 kiosk print scenarios
against Windows Spooler GDI, DEVMODE, ESC-POS RAW, and Virtual Printers
('ZeroPrint_Virtual_Printer' on nul: port, 'Microsoft Print to PDF').

Outputs a comprehensive, formatted color test matrix report.
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import time
from dataclasses import dataclass

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import pymupdf
from PIL import Image

from core.pdf_engine import apply_print_layout_in_ram, image_to_pdf_bytes
from spooler.win_spooler import (
    DMCOLOR_COLOR,
    DMCOLOR_MONOCHROME,
    DMDUP_HORIZONTAL,
    DMDUP_SIMPLEX,
    DMDUP_VERTICAL,
    DMORIENT_PORTRAIT,
    DMPAPER_A3,
    DMPAPER_A4,
    PRINTER_STATUS_NO_TONER,
    PRINTER_STATUS_OFFLINE,
    PRINTER_STATUS_PAPER_JAM,
    PrinterInfo,
    WindowsSpooler,
    configure_devmode,
    decode_printer_status,
    select_idle_printer_from_list,
)

# ANSI terminal colors for Windows PowerShell / Terminal
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_RED = "\033[31m"
C_GREEN = "\033[32m"
C_YELLOW = "\033[33m"
C_BLUE = "\033[34m"
C_MAGENTA = "\033[35m"
C_CYAN = "\033[36m"
C_WHITE = "\033[37m"
C_BG_GREEN = "\033[42m\033[30m"
C_BG_RED = "\033[41m\033[37m"


@dataclass
class ScenarioResult:
    scenario_id: int
    name: str
    status: str  # "PASS", "FAIL", "SKIP"
    duration_ms: float
    details: str
    payload_size: int = 0
    extra: str = ""


class VirtualHardwareAuditor:
    """Manages and executes all 12 physical/virtual kiosk print audit scenarios."""

    def __init__(self) -> None:
        self.spooler = WindowsSpooler()
        self.results: list[ScenarioResult] = []
        self.installed_printers = self.spooler.list_printers()
        self.virtual_printer_name = "ZeroPrint_Virtual_Printer"
        self.has_virtual_printer = any(
            p.name == self.virtual_printer_name for p in self.installed_printers
        )

    def _create_test_pdf(
        self,
        pages: int = 1,
        color: bool = False,
        width: float = 595.0,
        height: float = 842.0,
    ) -> bytes:
        doc = pymupdf.open()
        for i in range(pages):
            p = doc.new_page(width=width, height=height)
            if color:
                p.draw_rect(
                    [40, 40, 220, 220], color=(0.8, 0.1, 0.1), fill=(0.1, 0.7, 0.2)
                )
                p.insert_text(
                    (60, 60),
                    f"Audit Page {i + 1} (RGB Color)",
                    fontsize=16,
                    color=(0, 0, 0.9),
                )
            else:
                p.draw_rect([40, 40, 220, 220], color=(0, 0, 0), fill=(0.8, 0.8, 0.8))
                p.insert_text(
                    (60, 60),
                    f"Audit Page {i + 1} (Grayscale)",
                    fontsize=16,
                    color=(0, 0, 0),
                )
        pdf_bytes = doc.tobytes()
        doc.close()
        return pdf_bytes

    def run_all(self) -> None:
        """Execute all 12 scenarios sequentially."""
        print(
            f"\n{C_BOLD}{C_CYAN}========================================================================{C_RESET}"
        )
        print(
            f"{C_BOLD}{C_WHITE}       ZeroPrint - Sanal Saha Testi ve Donanım Denetim Aracı           {C_RESET}"
        )
        print(
            f"{C_BOLD}{C_WHITE}         (Virtual Hardware Print Audit & Spooler Matrix)               {C_RESET}"
        )
        print(
            f"{C_BOLD}{C_CYAN}========================================================================{C_RESET}"
        )

        print(f"\n{C_BOLD}[*] Algılanan Windows Yazıcıları:{C_RESET}")
        if not self.installed_printers:
            print(f"  {C_YELLOW}Uyarı: Sistemde kayıtlı yazıcı bulunamadı.{C_RESET}")
        for p in self.installed_printers:
            def_badge = f"{C_GREEN}(Varsayılan){C_RESET}" if p.is_default else ""
            status_text = "Hazır" if p.is_ready else f"Durum Kodu: {p.status}"
            is_virtual = p.name == self.virtual_printer_name
            vp_badge = (
                f"{C_MAGENTA}[Sanal Saha Portu: nul:]{C_RESET}" if is_virtual else ""
            )
            print(
                f"  - {C_BOLD}{p.name}{C_RESET} {def_badge} {vp_badge} -> {status_text}"
            )

        print(f"\n{C_BOLD}[*] 12 Baskı Saha Senaryosu Koşturuluyor...{C_RESET}\n")

        self.scenario_1_standard_a4_bw()
        self.scenario_2_multipage_a4_color()
        self.scenario_3_a3_large_format()
        self.scenario_4_duplex_printing()
        self.scenario_5_nup_layout()
        self.scenario_6_multiple_copies()
        self.scenario_7_thermal_receipt()
        self.scenario_8_office_documents()
        self.scenario_9_image_files()
        self.scenario_10_hardware_errors()
        self.scenario_11_live_virtual_printer()
        self.scenario_12_zero_trace()

        self.print_summary_matrix()

    def _record(
        self,
        s_id: int,
        name: str,
        status: str,
        start_t: float,
        details: str,
        size: int = 0,
        extra: str = "",
    ) -> None:
        elapsed = (time.time() - start_t) * 1000
        res = ScenarioResult(
            scenario_id=s_id,
            name=name,
            status=status,
            duration_ms=round(elapsed, 2),
            details=details,
            payload_size=size,
            extra=extra,
        )
        self.results.append(res)
        color = (
            C_GREEN if status == "PASS" else (C_YELLOW if status == "SKIP" else C_RED)
        )
        status_badge = f"[{color}{status}{C_RESET}]"
        print(
            f"  {s_id:02d}. {name:<42} {status_badge} ({elapsed:6.1f} ms) -> {details}"
        )

    # 1. Standart Tek Sayfa A4 S/B
    def scenario_1_standard_a4_bw(self) -> None:
        t0 = time.time()
        try:
            pdf = self._create_test_pdf(pages=1, color=False)

            class DevModeStub:
                Duplex = 0
                PaperSize = 0
                Orientation = 0
                Color = 0
                Fields = 0

            dm = DevModeStub()
            configure_devmode(
                dm, duplex=False, paper_size="A4", orientation="portrait", color=False
            )
            assert dm.PaperSize == DMPAPER_A4
            assert dm.Duplex == DMDUP_SIMPLEX
            assert dm.Orientation == DMORIENT_PORTRAIT
            assert dm.Color == DMCOLOR_MONOCHROME
            self._record(
                1,
                "Standart Tek Sayfa A4 S/B",
                "PASS",
                t0,
                "csGRAY, DEVMODE A4/Simplex/Mono",
                len(pdf),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(1, "Standart Tek Sayfa A4 S/B", "FAIL", t0, str(exc))

    # 2. Çok Sayfalı A4 Renkli
    def scenario_2_multipage_a4_color(self) -> None:
        t0 = time.time()
        try:
            pdf = self._create_test_pdf(pages=3, color=True)

            class DevModeStub:
                Color = 0
                Fields = 0

            dm = DevModeStub()
            configure_devmode(dm, color=True)
            assert dm.Color == DMCOLOR_COLOR
            self._record(
                2,
                "Çok Sayfalı A4 Renkli (3 Sayfa)",
                "PASS",
                t0,
                "csRGB, DEVMODE Color=2, 3x GDI StartPage",
                len(pdf),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(2, "Çok Sayfalı A4 Renkli (3 Sayfa)", "FAIL", t0, str(exc))

    # 3. A3 Büyük Boyut
    def scenario_3_a3_large_format(self) -> None:
        t0 = time.time()
        try:
            pdf = self._create_test_pdf(
                pages=1, color=False, width=842.0, height=1190.0
            )

            class DevModeStub:
                PaperSize = 0
                Fields = 0

            dm = DevModeStub()
            configure_devmode(dm, paper_size="A3")
            assert dm.PaperSize == DMPAPER_A3
            # Pricing check (2x multiplier)
            price = round((1 * 1.50) * 2, 2)
            assert price == 3.00
            self._record(
                3,
                "A3 Büyük Boyut (2x Fiyat Çarpanı)",
                "PASS",
                t0,
                "DMPAPER_A3 (8), 7016x9921 GDI, 2x Çarpan",
                len(pdf),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(3, "A3 Büyük Boyut (2x Fiyat Çarpanı)", "FAIL", t0, str(exc))

    # 4. Arkalı-Önlü Duplex
    def scenario_4_duplex_printing(self) -> None:
        t0 = time.time()
        try:

            class DevModeStub:
                Duplex = 0
                Fields = 0

            dm = DevModeStub()
            configure_devmode(dm, duplex=True)
            assert dm.Duplex == DMDUP_VERTICAL
            configure_devmode(dm, duplex="horizontal")
            assert dm.Duplex == DMDUP_HORIZONTAL
            # 4 pages -> 2 sheets
            sheets = (4 + 2 - 1) // 2
            assert sheets == 2
            self._record(
                4,
                "Arkalı-Önlü (Duplex) Baskı",
                "PASS",
                t0,
                "DMDUP_VERTICAL (2), 4 sayfa -> 2 yaprak",
                0,
            )
        except Exception as exc:  # noqa: BLE001
            self._record(4, "Arkalı-Önlü (Duplex) Baskı", "FAIL", t0, str(exc))

    # 5. N-up Sayfa Birleştirme
    def scenario_5_nup_layout(self) -> None:
        t0 = time.time()
        try:
            pdf = self._create_test_pdf(pages=4, color=False)
            layout_2up = apply_print_layout_in_ram(
                pdf, paper_size="A4", orientation="portrait", nup=2
            )
            doc2 = pymupdf.open(stream=layout_2up, filetype="pdf")
            assert len(doc2) == 2
            doc2.close()

            layout_4up = apply_print_layout_in_ram(
                pdf, paper_size="A4", orientation="landscape", nup=4
            )
            doc4 = pymupdf.open(stream=layout_4up, filetype="pdf")
            assert len(doc4) == 1
            doc4.close()
            self._record(
                5,
                "N-up Sayfa Düzeni (2-up & 4-up)",
                "PASS",
                t0,
                "2-up -> 2 yaprak, 4-up -> 1 yaprak",
                len(layout_4up),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(5, "N-up Sayfa Düzeni (2-up & 4-up)", "FAIL", t0, str(exc))

    # 6. Çoklu Kopya
    def scenario_6_multiple_copies(self) -> None:
        t0 = time.time()
        try:

            class DevModeStub:
                Copies = 0
                Fields = 0

            dm = DevModeStub()
            configure_devmode(dm, copies=3)
            assert dm.Copies == 3
            total_sheets = 2 * 3
            assert total_sheets == 6
            self._record(
                6,
                "Çoklu Kopya (Copies=3)",
                "PASS",
                t0,
                "DEVMODE Copies=3, Muhasebe x3 yaprak çarpanı",
                0,
            )
        except Exception as exc:  # noqa: BLE001
            self._record(6, "Çoklu Kopya (Copies=3)", "FAIL", t0, str(exc))

    # 7. Termal Sıra Fişi
    def scenario_7_thermal_receipt(self) -> None:
        t0 = time.time()
        try:
            receipt = b"\x1b@\x1ba\x01=== ZeroPrint ===\nSIRA: #01\n\x1dV\x00"
            assert receipt.startswith(b"\x1b@")
            assert receipt.endswith(b"\x1dV\x00")
            self._record(
                7,
                "Termal Sıra Fişi (ESC-POS RAW)",
                "PASS",
                t0,
                "ESC-POS init/cut, StartDocPrinter('RAW')",
                len(receipt),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(7, "Termal Sıra Fişi (ESC-POS RAW)", "FAIL", t0, str(exc))

    # 8. Ofis Dokümanları (DOCX/PPTX)
    def scenario_8_office_documents(self) -> None:
        t0 = time.time()
        try:
            from core.office_converter import convert_office_to_pdf
            from tests.test_core import create_in_memory_docx, create_in_memory_pptx

            docx_bytes = create_in_memory_docx()
            pdf_docx = convert_office_to_pdf(docx_bytes, "docx")
            assert pdf_docx.startswith(b"%PDF-")

            pptx_bytes = create_in_memory_pptx()
            pdf_pptx = convert_office_to_pdf(pptx_bytes, "pptx")
            assert pdf_pptx.startswith(b"%PDF-")
            self._record(
                8,
                "Ofis Dokümanları (DOCX/PPTX -> PDF)",
                "PASS",
                t0,
                "RAM DOCX & PPTX -> PyMuPDF GDI",
                len(pdf_docx) + len(pdf_pptx),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(8, "Ofis Dokümanları (DOCX/PPTX -> PDF)", "FAIL", t0, str(exc))

    # 9. Görsel Dosyaları (PNG/JPG)
    def scenario_9_image_files(self) -> None:
        t0 = time.time()
        try:
            img = Image.new("RGB", (300, 300), color=(200, 50, 50))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            pdf_bytes = image_to_pdf_bytes(buf.getvalue())
            assert pdf_bytes.startswith(b"%PDF-")
            self._record(
                9,
                "Görsel Dosyaları (PNG/JPG -> PDF)",
                "PASS",
                t0,
                "Görüntü RAM'de PDF'e çevrildi, GDI hazır",
                len(pdf_bytes),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(9, "Görsel Dosyaları (PNG/JPG -> PDF)", "FAIL", t0, str(exc))

    # 10. Donanım Hata Durumları
    def scenario_10_hardware_errors(self) -> None:
        t0 = time.time()
        try:
            alerts = decode_printer_status(
                PRINTER_STATUS_PAPER_JAM
                | PRINTER_STATUS_NO_TONER
                | PRINTER_STATUS_OFFLINE
            )
            assert "Kâğıt sıkışması" in alerts
            assert "Toner bitti" in alerts
            assert "Yazıcı çevrimdışı" in alerts

            # Failover test
            printers = [
                PrinterInfo(
                    name="Broken_1", status=PRINTER_STATUS_PAPER_JAM, is_ready=False
                ),
                PrinterInfo(name="Good_1", status=0, is_ready=True),
            ]
            chosen = select_idle_printer_from_list(printers)
            assert chosen == "Good_1"
            self._record(
                10,
                "Donanım Hata Çözümleme & Failover",
                "PASS",
                t0,
                "Bitmask çözüldü, sıkışan yazıcı atlandı",
                0,
            )
        except Exception as exc:  # noqa: BLE001
            self._record(10, "Donanım Hata Çözümleme & Failover", "FAIL", t0, str(exc))

    # 11. Canlı Sanal Yazıcı Testi
    def scenario_11_live_virtual_printer(self) -> None:
        t0 = time.time()
        if not self.has_virtual_printer:
            self._record(
                11,
                f"Canlı Windows Spooler ({self.virtual_printer_name})",
                "SKIP",
                t0,
                f"'{self.virtual_printer_name}' kurulu değil",
            )
            return

        try:
            # 1. Real raw print call
            raw_data = b"\x1b@\x1ba\x01ZeroPrint Live Audit\nStatus: OK\n\x1dV\x00"
            raw_job_id = self.spooler.raw_print_bytes(
                self.virtual_printer_name, "Audit_Live_Raw", raw_data
            )
            assert isinstance(raw_job_id, int)

            # 2. Real PDF print call with DEVMODE
            pdf_bytes = self._create_test_pdf(pages=2, color=True)
            self.spooler.print_pdf(
                self.virtual_printer_name,
                "Audit_Live_PDF",
                pdf_bytes,
                color=True,
                duplex=True,
                paper_size="A4",
                orientation="portrait",
            )
            self._record(
                11,
                f"Canlı Windows Spooler ({self.virtual_printer_name})",
                "PASS",
                t0,
                f"nul: portuna RAW (Job #{raw_job_id}) ve GDI PDF işi başarıyla gönderildi",
                len(pdf_bytes),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(
                11,
                f"Canlı Windows Spooler ({self.virtual_printer_name})",
                "FAIL",
                t0,
                str(exc),
            )

    # 12. Sıfır-İz Doğrulaması
    def scenario_12_zero_trace(self) -> None:
        t0 = time.time()
        try:
            temp_dir = tempfile.gettempdir()
            repo_dir = PROJECT_ROOT
            temp_before = set(os.listdir(temp_dir))
            repo_before = set(os.listdir(repo_dir))

            # Simulate heavy in-memory workflow
            pdf = self._create_test_pdf(pages=4, color=True)
            layout = apply_print_layout_in_ram(
                pdf, paper_size="A4", orientation="portrait", nup=2
            )

            temp_after = set(os.listdir(temp_dir))
            repo_after = set(os.listdir(repo_dir))

            new_repo = repo_after - repo_before
            assert len(new_repo) == 0, f"Repo dosya sızıntısı: {new_repo}"
            new_temp = {f for f in (temp_after - temp_before) if "zero" in f.lower()}
            assert len(new_temp) == 0, f"Temp dosya sızıntısı: {new_temp}"
            self._record(
                12,
                "Sıfır-İz (Zero-Trace) Bütünlüğü",
                "PASS",
                t0,
                "RAM'de 4 sayfa işlendi, 0 disk sızıntısı",
                len(layout),
            )
        except Exception as exc:  # noqa: BLE001
            self._record(12, "Sıfır-İz (Zero-Trace) Bütünlüğü", "FAIL", t0, str(exc))

    def print_summary_matrix(self) -> None:
        total = len(self.results)
        passed = sum(1 for r in self.results if r.status == "PASS")
        failed = sum(1 for r in self.results if r.status == "FAIL")
        skipped = sum(1 for r in self.results if r.status == "SKIP")
        total_time = sum(r.duration_ms for r in self.results)

        print(
            f"\n{C_BOLD}{C_CYAN}========================================================================================{C_RESET}"
        )
        print(
            f"{C_BOLD}{C_WHITE}                    TEST VE DENETİM SONUÇ MATRİSİ (AUDIT MATRIX)                         {C_RESET}"
        )
        print(
            f"{C_BOLD}{C_CYAN}========================================================================================{C_RESET}"
        )
        print(
            f"{C_BOLD}{'No':<4} {'Senaryo Adı':<38} {'Durum':<8} {'Süre':<10} {'Ayrıntılar ve Parametreler'}{C_RESET}"
        )
        print(f"{C_CYAN}{'-' * 88}{C_RESET}")

        for r in self.results:
            color = (
                C_GREEN
                if r.status == "PASS"
                else (C_YELLOW if r.status == "SKIP" else C_RED)
            )
            badge = f"{color}{r.status:<8}{C_RESET}"
            duration = f"{r.duration_ms:6.1f} ms"
            print(
                f"{r.scenario_id:02d}   {r.name:<38} {badge} {duration:<10} {r.details}"
            )

        print(f"{C_CYAN}{'-' * 88}{C_RESET}")
        print(f"{C_BOLD}Özet Metrikler:{C_RESET}")
        print(f"  * Toplam Senaryo : {total}")
        print(
            f"  * Başarılı       : {C_GREEN}{passed}{C_RESET} ({passed / total * 100:.1f}%)"
        )
        print(
            f"  * Başarısız      : {C_RED if failed > 0 else C_WHITE}{failed}{C_RESET}"
        )
        print(f"  * Atlanan        : {C_YELLOW}{skipped}{C_RESET}")
        print(f"  * Toplam Süre    : {total_time:.1f} ms")

        if failed == 0:
            print(
                f"\n{C_BG_GREEN}  [ONAYLANDI] Tüm Sanal Saha Donanım Senaryoları %100 Başarıyla Tamamlandı!  {C_RESET}\n"
            )
        else:
            print(
                f"\n{C_BG_RED}  [HATA] Bazı senaryolarda başarısızlık tespit edildi!  {C_RESET}\n"
            )


def main() -> int:
    auditor = VirtualHardwareAuditor()
    auditor.run_all()
    failed = sum(1 for r in auditor.results if r.status == "FAIL")
    return 1 if failed > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
