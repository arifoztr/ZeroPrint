"""ZeroPrint --onedir (COLLECT) Dağıtım İnşa ve Doğrulama Betiği (scripts/build_exe.py).

Kullanım:
  python scripts/build_exe.py --verify    # Paketleme ön koşullarını ve ZeroPrint.spec dosyasını doğrular
  python scripts/build_exe.py --dry-run   # --verify ile aynı (inşa etmeden doğrulama yapar)
  python scripts/build_exe.py             # PyInstaller ile dist/ZeroPrint/ZeroPrint.exe paketini üretir
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import shutil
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
    "exclude_binaries=True",
    "COLLECT",
    "upx=False",
    "setuptools",
    "pkg_resources",
    "distutils",
    "_distutils_hack",
    "pymupdf.layout",
    "pymupdf_layout",
    "pymupdf4llm",
    "onnxruntime",
    "opentelemetry.sdk",
    "unittest",
    "pymupdf/layout",
    "pymupdf/mupdf-devel",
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
    "zeroprint.ico",
)


def get_project_root() -> Path:
    """Proje kök dizinini döndürür."""
    return Path(__file__).resolve().parent.parent


def is_pyinstaller_installed() -> bool:
    """PyInstaller modülünün mevcut Python ortamında kurulu olup olmadığını kontrol eder."""
    return importlib.util.find_spec("PyInstaller") is not None


def _spec_embeds_cloudflared(spec_text: str) -> bool:
    """ZeroPrint.spec içinde cloudflared ikilisinin datas içine gömülüp gömülmediğini denetler."""
    try:
        tree = ast.parse(spec_text)
    except SyntaxError:
        return "datas.append" in spec_text and "cloudflared" in spec_text

    for node in ast.walk(tree):
        # datas = [...] içinde cloudflared referansı
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "datas":
                    segment = ast.get_source_segment(spec_text, node.value) or ""
                    if "cloudflared" in segment.lower():
                        return True
        # datas.append(...) içinde cloudflared veya _cf_path referansı
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "datas"
            and node.func.attr in ("append", "extend")
        ):
            segment = ast.get_source_segment(spec_text, node) or ""
            if "cloudflared" in segment.lower() or "_cf_path" in segment:
                return True
    return False


def verify_packaging_layout(project_root: Path | None = None) -> dict[str, object]:
    """Proje kaynaklarını, statik istemci dosyalarını ve ZeroPrint.spec içeriğini doğrular."""
    root = project_root or get_project_root()
    missing_paths: list[str] = []
    missing_spec_tokens: list[str] = []
    forbidden_spec_patterns: list[str] = []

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
        if _spec_embeds_cloudflared(spec_text):
            forbidden_spec_patterns.append("cloudflared_embedded_in_datas")
    else:
        missing_spec_tokens.extend(REQUIRED_SPEC_TOKENS)

    ok = (
        len(missing_paths) == 0
        and len(missing_spec_tokens) == 0
        and len(forbidden_spec_patterns) == 0
    )
    return {
        "ok": ok,
        "project_root": str(root),
        "missing_paths": missing_paths,
        "missing_spec_tokens": missing_spec_tokens,
        "forbidden_spec_patterns": forbidden_spec_patterns,
        "pyinstaller_installed": is_pyinstaller_installed(),
    }


def copy_external_tools(project_root: Path, dist_dir: Path) -> list[Path]:
    """Mevcut cloudflared ikilisini dist/ZeroPrint/tools/ altına harici araç olarak kopyalar."""
    copied: list[Path] = []
    src_tools = project_root / "tools"
    dest_tools = dist_dir / "tools"
    for name in ("cloudflared.exe", "cloudflared"):
        src = src_tools / name
        if src.is_file():
            dest_tools.mkdir(parents=True, exist_ok=True)
            dst = dest_tools / name
            shutil.copy2(src, dst)
            copied.append(dst)
    return copied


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
    """Doğrulama veya tam PyInstaller --onedir inşa sürecini yürütür."""
    root = project_root or get_project_root()
    report = verify_packaging_layout(root)

    print("=" * 68)
    print("  ZeroPrint — --onedir (COLLECT) Paketleme ve Doğrulama Aracı")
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
        if report["forbidden_spec_patterns"]:
            print(
                "  [HATA] ZeroPrint.spec içinde yasaklı tanımlar: "
                f"{', '.join(report['forbidden_spec_patterns'])}"
            )
        return 1

    has_cloudflared = any(
        (root / "tools" / name).is_file() for name in ("cloudflared.exe", "cloudflared")
    )
    print("  * Kaynak & Spec Kontrolü: BAŞARILI (Tüm modüller ve client/ hazır)")
    print(
        "  * Cloudflared Paketi   : "
        + (
            "Harici (tools/cloudflared.exe -> dist/ZeroPrint/tools/)"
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

    dist_dir = root / "dist" / "ZeroPrint"
    exe_name = "ZeroPrint.exe" if sys.platform == "win32" else "ZeroPrint"
    exe_path = dist_dir / exe_name
    internal_dir = dist_dir / "_internal"
    if not exe_path.is_file() or not internal_dir.is_dir():
        print(
            f"  [HATA] Beklenen --onedir çıktısı bulunamadı: {exe_path} / {internal_dir}"
        )
        return 1

    copied_tools = copy_external_tools(root, dist_dir)
    print("-" * 68)
    print(f"  [OK] --onedir (COLLECT) paketi üretildi: {dist_dir}")
    print(f"       Çalıştırılabilir : {exe_path}")
    print(f"       Bağımlılıklar    : {internal_dir}")
    if copied_tools:
        for tool_path in copied_tools:
            print(f"       Harici Araç      : {tool_path}")
    else:
        print(
            "       Harici Araç      : tools/cloudflared bulunamadı (Yerel Wi-Fi modu)"
        )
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
