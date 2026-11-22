"""Unit and integration tests for ZeroPrint single-file (.exe / PyInstaller) packaging infrastructure."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import kiosk_desktop
import server.main
from scripts.build_exe import (
    REQUIRED_CLIENT_DIRS,
    REQUIRED_CLIENT_FILES,
    REQUIRED_SPEC_TOKENS,
    build_pyinstaller_command,
    run_build,
    verify_packaging_layout,
)
from scripts.build_exe import (
    main as build_exe_main,
)
from server.main import create_app, get_client_dir, get_resource_base_dir

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_get_resource_base_dir_normal_mode(monkeypatch) -> None:
    """In normal (unfrozen) Python execution, get_resource_base_dir returns the project root."""
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    resolved = get_resource_base_dir()
    assert resolved == PROJECT_ROOT
    assert (resolved / "client" / "kiosk" / "index.html").is_file()
    assert get_client_dir() == PROJECT_ROOT / "client"


def test_get_resource_base_dir_frozen_meipass_mode(monkeypatch, tmp_path: Path) -> None:
    """When frozen with PyInstaller (sys.frozen=True and sys._MEIPASS set), returns Path(sys._MEIPASS)."""
    fake_meipass = tmp_path / "_MEI99999"
    fake_meipass.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)

    resolved = server.main.get_resource_base_dir()
    assert resolved == fake_meipass
    assert server.main.get_client_dir() == fake_meipass / "client"


def test_create_app_serves_static_client_from_frozen_meipass(
    monkeypatch, tmp_path: Path
) -> None:
    """FastAPI create_app() mounts and serves client/kiosk, mobile, and station from sys._MEIPASS when frozen."""
    fake_meipass = tmp_path / "_MEI_BUNDLE"
    for sub in ("kiosk", "mobile", "station"):
        sub_dir = fake_meipass / "client" / sub
        sub_dir.mkdir(parents=True, exist_ok=True)
        (sub_dir / "index.html").write_text(
            f"<html><body>Frozen {sub} bundle</body></html>",
            encoding="utf-8",
        )

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)

    app = create_app()
    client = TestClient(app)

    for sub in ("kiosk", "mobile", "station"):
        res = client.get(f"/client/{sub}/index.html")
        assert res.status_code == 200
        assert f"Frozen {sub} bundle" in res.text


def test_kiosk_desktop_get_app_base_dir_normal_and_frozen(
    monkeypatch, tmp_path: Path
) -> None:
    """kiosk_desktop.get_app_base_dir returns script dir normally and sys.executable parent when frozen."""
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert kiosk_desktop.get_app_base_dir() == PROJECT_ROOT

    fake_dist_dir = tmp_path / "dist"
    fake_dist_dir.mkdir(parents=True, exist_ok=True)
    fake_exe = fake_dist_dir / "ZeroPrint.exe"
    fake_exe.write_bytes(b"MZ")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert kiosk_desktop.get_app_base_dir() == fake_dist_dir.resolve()


def test_kiosk_desktop_find_cloudflared_and_logs_in_frozen_mode(
    monkeypatch, tmp_path: Path
) -> None:
    """When frozen, find_cloudflared and ensure_standard_streams resolve tools/ next to ZeroPrint.exe."""
    fake_dist = tmp_path / "ZeroPrintRelease"
    tools_dir = fake_dist / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)

    fake_exe = fake_dist / "ZeroPrint.exe"
    fake_exe.write_bytes(b"MZ")

    fake_cloudflared = tools_dir / "cloudflared.exe"
    fake_cloudflared.write_bytes(b"MZ-CLOUDFLARED")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    found_bin = kiosk_desktop.find_cloudflared()
    assert found_bin is not None
    assert Path(found_bin).resolve() == fake_cloudflared.resolve()

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    kiosk_desktop.ensure_standard_streams()
    try:
        assert sys.stdout is not None
        assert sys.stderr is not None
        sys.stdout.write("frozen startup log check\n")
        sys.stdout.flush()
    finally:
        if hasattr(sys.stdout, "close"):
            sys.stdout.close()
        if hasattr(sys.stderr, "close"):
            sys.stderr.close()

    expected_log = tools_dir / "kiosk_startup.log"
    assert expected_log.is_file()
    assert "frozen startup log check" in expected_log.read_text(encoding="utf-8")


def test_zeroprint_spec_and_verify_packaging_layout() -> None:
    """ZeroPrint.spec and verify_packaging_layout validate all required modules and client assets."""
    report = verify_packaging_layout(PROJECT_ROOT)
    assert report["ok"] is True
    assert report["missing_paths"] == []
    assert report["missing_spec_tokens"] == []

    spec_file = PROJECT_ROOT / "ZeroPrint.spec"
    assert spec_file.is_file()
    spec_content = spec_file.read_text(encoding="utf-8")

    for token in REQUIRED_SPEC_TOKENS:
        assert token in spec_content

    for client_dir in REQUIRED_CLIENT_DIRS:
        assert (PROJECT_ROOT / client_dir).is_dir()

    for client_file in REQUIRED_CLIENT_FILES:
        assert (PROJECT_ROOT / client_file).is_file()


def test_build_exe_cli_verify_and_dry_run() -> None:
    """scripts/build_exe.py --verify and --dry-run return exit code 0 and validate spec command."""
    assert build_exe_main(["--verify"]) == 0
    assert build_exe_main(["--dry-run"]) == 0

    cmd = build_pyinstaller_command(PROJECT_ROOT, clean=True)
    assert "-m" in cmd
    assert "PyInstaller" in cmd
    assert "--clean" in cmd
    assert str(PROJECT_ROOT / "ZeroPrint.spec") in cmd

    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "build_exe.py"), "--verify"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "BAŞARILI" in proc.stdout


def test_build_exe_detects_missing_files_in_incomplete_root(tmp_path: Path) -> None:
    """verify_packaging_layout and run_build return failure when required files or spec are missing."""
    report = verify_packaging_layout(tmp_path)
    assert report["ok"] is False
    assert len(report["missing_paths"]) > 0
    assert run_build(verify_only=True, project_root=tmp_path) == 1

    # Also test graceful exit code 2 when PyInstaller is not installed during non-verify build
    with patch("scripts.build_exe.is_pyinstaller_installed", return_value=False):
        assert run_build(verify_only=False, project_root=PROJECT_ROOT) == 2


def test_find_cloudflared_uses_bundled_meipass_when_moved(
    monkeypatch, tmp_path: Path
) -> None:
    """When ZeroPrint.exe is moved without external tools/, find_cloudflared resolves sys._MEIPASS/tools/."""
    import server.tunnel

    moved_dir = tmp_path / "C_ZeroPrint"
    moved_dir.mkdir(parents=True, exist_ok=True)
    moved_exe = moved_dir / "ZeroPrint.exe"
    moved_exe.write_bytes(b"MZ")

    meipass_dir = tmp_path / "_MEI_BUNDLED"
    meipass_tools = meipass_dir / "tools"
    meipass_tools.mkdir(parents=True, exist_ok=True)
    bundled_cf = meipass_tools / "cloudflared.exe"
    bundled_cf.write_bytes(b"MZ-BUNDLED")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(moved_exe))
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass_dir), raising=False)
    monkeypatch.setattr("shutil.which", lambda _name: None)

    assert server.tunnel.get_base_dir() == moved_dir.resolve()
    assert Path(server.tunnel.find_cloudflared()).resolve() == bundled_cf.resolve()
    assert Path(kiosk_desktop.find_cloudflared()).resolve() == bundled_cf.resolve()

    # External tools/cloudflared.exe next to ZeroPrint.exe overrides the bundled copy.
    external_tools = moved_dir / "tools"
    external_tools.mkdir(parents=True, exist_ok=True)
    external_cf = external_tools / "cloudflared.exe"
    external_cf.write_bytes(b"MZ-EXTERNAL")

    assert Path(server.tunnel.find_cloudflared()).resolve() == external_cf.resolve()
    assert Path(kiosk_desktop.find_cloudflared()).resolve() == external_cf.resolve()


def test_kiosk_desktop_is_zeroprint_running_verifies_health_payload() -> None:
    """is_zeroprint_running returns True only when /api/health returns service=='ZeroPrint'."""
    ok_resp = MagicMock()
    ok_resp.status = 200
    ok_resp.read.return_value = json.dumps(
        {"status": "ok", "service": "ZeroPrint", "mode": "zero-trace"}
    ).encode("utf-8")
    ok_resp.__enter__.return_value = ok_resp

    with patch("urllib.request.urlopen", return_value=ok_resp):
        assert kiosk_desktop.is_zeroprint_running("127.0.0.1", 8000) is True

    other_resp = MagicMock()
    other_resp.status = 200
    other_resp.read.return_value = json.dumps({"service": "OtherApp"}).encode("utf-8")
    other_resp.__enter__.return_value = other_resp

    with patch("urllib.request.urlopen", return_value=other_resp):
        assert kiosk_desktop.is_zeroprint_running("127.0.0.1", 8000) is False

    with patch("urllib.request.urlopen", side_effect=OSError("connection refused")):
        assert kiosk_desktop.is_zeroprint_running("127.0.0.1", 8000) is False


def test_kiosk_desktop_main_rejects_foreign_port_conflict(monkeypatch) -> None:
    """main() does not open the browser and exits with code 1 if port is used by a non-ZeroPrint service."""
    monkeypatch.setattr(sys, "argv", ["kiosk_desktop.py", "--silent"])

    with (
        patch("kiosk_desktop.is_zeroprint_running", return_value=False),
        patch("kiosk_desktop.is_port_in_use", return_value=True),
        patch("kiosk_desktop.launch_app_browser") as mock_browser,
        patch("kiosk_desktop.run_server") as mock_run_server,
        pytest.raises(SystemExit) as exc_info,
    ):
        kiosk_desktop.main()

    assert exc_info.value.code == 1
    mock_browser.assert_not_called()
    mock_run_server.assert_not_called()


def test_kiosk_desktop_main_opens_browser_when_zeroprint_healthy(monkeypatch) -> None:
    """main() opens Kiosk browser when /api/health confirms ZeroPrint is already running."""
    monkeypatch.setattr(sys, "argv", ["kiosk_desktop.py"])

    with (
        patch("kiosk_desktop.is_zeroprint_running", return_value=True),
        patch("kiosk_desktop.is_port_in_use", return_value=True),
        patch("kiosk_desktop.launch_app_browser") as mock_browser,
        patch("kiosk_desktop.run_server") as mock_run_server,
    ):
        kiosk_desktop.main()

    mock_browser.assert_called_once_with(kiosk_desktop.KIOSK_URL)
    mock_run_server.assert_not_called()


def test_brand_logo_assets_and_favicon_route() -> None:
    """Official ZeroPrint brand assets exist, are served cleanly, and are linked by all 3 UIs."""
    from fastapi.testclient import TestClient

    from server.app import create_app

    assets_dir = PROJECT_ROOT / "client" / "assets"
    assert (assets_dir / "zeroprint-logo.svg").is_file()
    assert (assets_dir / "zeroprint-icon-512.png").is_file()
    assert (assets_dir / "zeroprint.ico").is_file()

    client = TestClient(create_app())
    ico_res = client.get("/favicon.ico")
    assert ico_res.status_code == 200
    assert len(ico_res.content) > 1000

    # Tunnel/public clients can also load favicon and logo SVG cleanly
    tunnel_ico = client.get(
        "/favicon.ico",
        headers={"CF-Connecting-IP": "198.51.100.10", "CF-Ray": "test-ray"},
    )
    assert tunnel_ico.status_code == 200

    svg_res = client.get("/client/assets/zeroprint-logo.svg")
    assert svg_res.status_code == 200
    assert "<svg" in svg_res.text

    for page in ("kiosk", "mobile", "station"):
        html = (PROJECT_ROOT / "client" / page / "index.html").read_text(
            encoding="utf-8"
        )
        assert "/client/assets/zeroprint-logo.svg" in html
        assert "/favicon.ico" in html
