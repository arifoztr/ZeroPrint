"""ZeroPrint Tek Parça Dağıtım (.exe) İnşa ve Doğrulama Betiği (scripts/build_exe.py).

Kullanım:
  python scripts/build_exe.py --verify    # Paketleme ön koşullarını ve ZeroPrint.spec dosyasını doğrular
  python scripts/build_exe.py --dry-run   # --verify ile aynı (inşa etmeden doğrulama yapar)
  python scripts/build_exe.py             # PyInstaller ile dist/ZeroPrint.exe dosyasını üretir
"""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

REQUIRED_CLIENT_DIRS: tuple[str, ...] = (
    "client/assets",
    "client/kiosk",
    "client/mobile",
    "client/station",
)

REQUIRED_CLIENT_FILES: tuple[str, ...] = (
    "client/assets/zeroprint-logo.svg",
    "client/assets/zeroprint.ico",
    "client/kiosk/index.html",
    "client/mobile/index.html",
    "client/station/index.html",
)

REQUIRED_SOURCE_PATHS: tuple[str, ...] = (
    "kiosk_desktop.py",
    "ZeroPrint.spec",
    "server/main.py",
    "server/app.py",
    "server/routes.py",
    "server/state.py",
    "server/tunnel.py",
    "server/websocket.py",
    "server/routers/__init__.py",
    "server/routers/common.py",
    "server/routers/jobs.py",
    "server/routers/kiosk.py",
    "server/routers/accounting.py",
    "server/routers/supplies.py",
    "core/sanitizer.py",
    "core/security.py",
    "core/memory_store.py",
    "core/pdf_engine.py",
    "core/office_converter.py",
    "core/accounting.py",
    "core/supplies.py",
    "core/snmp_supplies.py",
    "core/autopilot.py",
    "core/image_scanner.py",
    "core/status_tracker.py",
    "spooler/win_spooler.py",
)

REQUIRED_SPEC_TOKENS: tuple[str, ...] = (
    "kiosk_desktop.py",
    "ZeroPrint",
    "console=False",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "server.main",
    "server.routes",
    "server.state",
    "server.tunnel",
    "server.websocket",
    "server.routers",
    "server.routers.common",
    "server.routers.jobs",
    "server.routers.kiosk",
    "server.routers.accounting",
    "server.routers.supplies",
    "core.sanitizer",
    "core.security",
    "core.memory_store",
    "core.pdf_engine",
    "core.office_converter",
    "core.accounting",
    "core.supplies",
    "core.snmp_supplies",
    "core.autopilot",
    "core.image_scanner",
    "core.status_tracker",
    "spooler.win_spooler",
    "pymupdf",
    "fitz",
    "PIL",
    "cryptography",
    "multipart",
    "cloudflared",
    "zeroprint.ico",
)


def get_project_root() -> Path:
    """Proje kök dizinini döndürür."""
    return Path(__file__).resolve().parent.parent


def is_pyinstaller_installed() -> bool:
    """PyInstaller modülünün mevcut Python ortamında kurulu olup olmadığını kontrol eder."""
    return importlib.util.find_spec("PyInstaller") is not None


def verify_packaging_layout(project_root: Path | None = None) -> dict[str, object]:
    """Proje kaynaklarını, statik istemci dosyalarını ve ZeroPrint.spec içeriğini doğrular."""
    root = project_root or get_project_root()
    missing_paths: list[str] = []
    missing_spec_tokens: list[str] = []

    for rel_dir in REQUIRED_CLIENT_DIRS:
        if not (root / rel_dir).is_dir():
            missing_paths.append(rel_dir)

    for rel_file in (*REQUIRED_CLIENT_FILES, *REQUIRED_SOURCE_PATHS):
        if not (root / rel_file).is_file():
            missing_paths.append(rel_file)

    spec_path = root / "ZeroPrint.spec"
    if spec_path.is_file():
        spec_text = spec_path.read_text(encoding="utf-8")
        for token in REQUIRED_SPEC_TOKENS:
            if token not in spec_text:
                missing_spec_tokens.append(token)
    else:
        missing_spec_tokens.extend(REQUIRED_SPEC_TOKENS)

    ok = len(missing_paths) == 0 and len(missing_spec_tokens) == 0
    return {
        "ok": ok,
        "project_root": str(root),
        "missing_paths": missing_paths,
        "missing_spec_tokens": missing_spec_tokens,
        "pyinstaller_installed": is_pyinstaller_installed(),
    }


def build_pyinstaller_command(
    project_root: Path | None = None, clean: bool = True
) -> list[str]:
    """PyInstaller inşa komut satırı argüman listesini oluşturur."""
    root = project_root or get_project_root()
    spec_file = root / "ZeroPrint.spec"
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm"]
    if clean:
        cmd.append("--clean")
    cmd.append(str(spec_file))
    return cmd


def run_build(
    verify_only: bool = False,
    clean: bool = True,
    project_root: Path | None = None,
) -> int:
    """Doğrulama veya tam PyInstaller .exe inşa sürecini yürütür."""
    root = project_root or get_project_root()
    report = verify_packaging_layout(root)

    print("=" * 68)
    print("  ZeroPrint — Tek Parça (.exe) Paketleme ve Doğrulama Aracı")
    print("=" * 68)
    print(f"  * Proje Dizini         : {report['project_root']}")
    print(
        f"  * PyInstaller Durumu   : {'Kurulu' if report['pyinstaller_installed'] else 'Kurulu Değil'}"
    )

    if not report["ok"]:
        if report["missing_paths"]:
            print(
                f"  [HATA] Eksik dosya/dizinler: {', '.join(report['missing_paths'])}"
            )
        if report["missing_spec_tokens"]:
            print(
                f"  [HATA] ZeroPrint.spec içinde eksik tanımlar: {', '.join(report['missing_spec_tokens'])}"
            )
        return 1

    has_cloudflared = any(
        (root / "tools" / name).is_file() for name in ("cloudflared.exe", "cloudflared")
    )
    print("  * Kaynak & Spec Kontrolü: BAŞARILI (Tüm modüller ve client/ hazır)")
    print(
        "  * Cloudflared Paketi   : "
        + (
            "Gömülü (tools/cloudflared)"
            if has_cloudflared
            else "Bulunamadı (Yerel Wi-Fi modu)"
        )
    )

    if verify_only:
        cmd_preview = " ".join(build_pyinstaller_command(root, clean=clean))
        print(f"  * İnşa Komutu (Önizleme): {cmd_preview}")
        print("=" * 68)
        return 0

    if not report["pyinstaller_installed"]:
        print("-" * 68)
        print("  [UYARI] PyInstaller bu sanal ortamda kurulu değil.")
        print("  Kurmak için şu komutu çalıştırın:")
        print(f'    "{sys.executable}" -m pip install pyinstaller')
        print("=" * 68)
        return 2

    cmd = build_pyinstaller_command(root, clean=clean)
    print(f"  * PyInstaller çalıştırılıyor: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=str(root), check=False)
    if result.returncode != 0:
        print(
            f"  [HATA] PyInstaller inşa süreci hata kodu ile döndü: {result.returncode}"
        )
        return result.returncode

    exe_path = (
        root / "dist" / ("ZeroPrint.exe" if sys.platform == "win32" else "ZeroPrint")
    )
    print("-" * 68)
    print(f"  [OK] Tek parça çalıştırılabilir paket üretildi: {exe_path}")
    print("=" * 68)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ZeroPrint PyInstaller (.exe) paketleme ve doğrulama aracı."
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Sadece kaynak dosyaları ve ZeroPrint.spec yapılandırmasını doğrular.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="--verify ile aynıdır; PyInstaller çalıştırmadan hazırlık kontrolü yapar.",
    )
    parser.add_argument(
        "--no-clean",
        action="store_true",
        help="PyInstaller --clean bayrağını devre dışı bırakır.",
    )
    args = parser.parse_args(argv)
    verify_mode = bool(args.verify or args.dry_run)
    return run_build(verify_only=verify_mode, clean=not args.no_clean)


if __name__ == "__main__":
    raise SystemExit(main())
