# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller directory-bundle (--onedir) executable specification for ZeroPrint (dist/ZeroPrint/ZeroPrint.exe)."""

import os
from pathlib import Path

block_cipher = None

PROJECT_ROOT = Path(SPECPATH).resolve() if "SPECPATH" in globals() else Path.cwd()

datas = [
    (str(PROJECT_ROOT / "client" / "assets"), os.path.join("client", "assets")),
    (str(PROJECT_ROOT / "client" / "kiosk"), os.path.join("client", "kiosk")),
    (str(PROJECT_ROOT / "client" / "mobile"), os.path.join("client", "mobile")),
    (str(PROJECT_ROOT / "client" / "station"), os.path.join("client", "station")),
]

# cloudflared.exe is distributed externally in tools/cloudflared.exe next to ZeroPrint.exe.

hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "server.main",
    "server.app",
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
    "pypdf",
    "PIL",
    "cryptography",
    "multipart",
    "qrcode",
]

a = Analysis(
    ["kiosk_desktop.py"],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "setuptools",
        "pkg_resources",
        "distutils",
        "_distutils_hack",
        "pymupdf.layout",
        "pymupdf_layout",
        "pymupdf4llm",
        "onnxruntime",
        "opentelemetry.sdk",
        "opentelemetry.exporter",
        "unittest",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

_EXCLUDED_TOC_PREFIXES = (
    "pymupdf/layout/",
    "pymupdf/mupdf-devel/",
    "tools/cloudflared",
)


def _keep_toc_entry(entry: tuple[str, ...]) -> bool:
    dest = str(entry[0]).replace("\\", "/").lstrip("/").lower()
    if dest in ("pymupdf/layout", "pymupdf/mupdf-devel"):
        return False
    return not dest.startswith(_EXCLUDED_TOC_PREFIXES)


a.datas[:] = [entry for entry in a.datas if _keep_toc_entry(entry)]
a.binaries[:] = [entry for entry in a.binaries if _keep_toc_entry(entry)]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ZeroPrint",
    icon=str(PROJECT_ROOT / "client" / "assets" / "zeroprint.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ZeroPrint",
)
