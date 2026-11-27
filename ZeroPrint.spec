# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller single-file executable specification for ZeroPrint (ZeroPrint.exe)."""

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

# Embed cloudflared into the single-file bundle when present so moving ZeroPrint.exe
# to another folder (e.g. C:\ZeroPrint\) preserves automatic mobile QR tunneling.
for _cf_name in ("cloudflared.exe", "cloudflared"):
    _cf_path = PROJECT_ROOT / "tools" / _cf_name
    if _cf_path.is_file():
        datas.append((str(_cf_path), "tools"))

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
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="ZeroPrint",
    icon=str(PROJECT_ROOT / "client" / "assets" / "zeroprint.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
