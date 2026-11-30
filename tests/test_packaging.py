"""Unit and integration tests for ZeroPrint --onedir (PyInstaller), launcher (R1), and kiosk bootstrap (R3)."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import socket
import subprocess
import sys
import threading
import time
import uuid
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
    copy_external_tools,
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
    """ZeroPrint.spec and verify_packaging_layout validate --onedir, R2 excludes, and client assets."""
    report = verify_packaging_layout(PROJECT_ROOT)
    assert report["ok"] is True
    assert report["missing_paths"] == []
    assert report["missing_spec_tokens"] == []
    assert report["forbidden_spec_patterns"] == []

    spec_file = PROJECT_ROOT / "ZeroPrint.spec"
    assert spec_file.is_file()
    spec_content = spec_file.read_text(encoding="utf-8")

    for token in REQUIRED_SPEC_TOKENS:
        assert token in spec_content

    assert "COLLECT(" in spec_content
    assert "exclude_binaries=True" in spec_content
    assert "upx=False" in spec_content
    assert "upx=True" not in spec_content
    assert "datas.append" not in spec_content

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


def test_verify_packaging_layout_rejects_embedded_cloudflared_in_spec(
    tmp_path: Path,
) -> None:
    """verify_packaging_layout fails when ZeroPrint.spec embeds cloudflared in datas."""
    for rel_dir in REQUIRED_CLIENT_DIRS:
        (tmp_path / rel_dir).mkdir(parents=True, exist_ok=True)
    for rel_file in REQUIRED_CLIENT_FILES:
        p = tmp_path / rel_file
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("stub", encoding="utf-8")

    from scripts.build_exe import REQUIRED_SOURCE_PATHS

    for rel_src in REQUIRED_SOURCE_PATHS:
        if rel_src == "ZeroPrint.spec":
            continue
        p = tmp_path / rel_src
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("", encoding="utf-8")

    spec_text = (PROJECT_ROOT / "ZeroPrint.spec").read_text(encoding="utf-8")
    bad_spec = (
        spec_text
        + '\ndatas.append((str(PROJECT_ROOT / "tools" / "cloudflared.exe"), "tools"))\n'
    )
    (tmp_path / "ZeroPrint.spec").write_text(bad_spec, encoding="utf-8")

    report = verify_packaging_layout(tmp_path)
    assert report["ok"] is False
    assert "cloudflared_embedded_in_datas" in report["forbidden_spec_patterns"]


def test_copy_external_tools_copies_cloudflared_when_present(tmp_path: Path) -> None:
    """copy_external_tools copies tools/cloudflared.exe to dist/ZeroPrint/tools/ without embedding."""
    dist_dir = tmp_path / "dist" / "ZeroPrint"
    dist_dir.mkdir(parents=True, exist_ok=True)

    # Without cloudflared present -> returns empty list and creates no extra folder
    assert copy_external_tools(tmp_path, dist_dir) == []
    assert not (dist_dir / "tools").exists()

    # With cloudflared.exe present -> copied externally
    src_tools = tmp_path / "tools"
    src_tools.mkdir(parents=True, exist_ok=True)
    src_cf = src_tools / "cloudflared.exe"
    src_cf.write_bytes(b"MZ-TEST-CLOUDFLARED")

    copied = copy_external_tools(tmp_path, dist_dir)
    dst_cf = dist_dir / "tools" / "cloudflared.exe"
    assert copied == [dst_cf]
    assert dst_cf.is_file()
    assert dst_cf.read_bytes() == b"MZ-TEST-CLOUDFLARED"


def test_run_build_onedir_validates_output_and_copies_cloudflared(
    tmp_path: Path,
) -> None:
    """run_build validates dist/ZeroPrint/ZeroPrint.exe + _internal/ and copies external cloudflared."""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    (tools_dir / "cloudflared.exe").write_bytes(b"CF-BIN")

    fake_report = {
        "ok": True,
        "project_root": str(tmp_path),
        "missing_paths": [],
        "missing_spec_tokens": [],
        "forbidden_spec_patterns": [],
        "pyinstaller_installed": True,
    }

    def _fake_pyinstaller(cmd, cwd=None, check=False):
        dist_dir = tmp_path / "dist" / "ZeroPrint"
        (dist_dir / "_internal").mkdir(parents=True, exist_ok=True)
        exe_name = "ZeroPrint.exe" if sys.platform == "win32" else "ZeroPrint"
        (dist_dir / exe_name).write_bytes(b"MZ-EXE")
        return MagicMock(returncode=0)

    with (
        patch("scripts.build_exe.verify_packaging_layout", return_value=fake_report),
        patch("subprocess.run", side_effect=_fake_pyinstaller),
    ):
        rc = run_build(verify_only=False, project_root=tmp_path)

    assert rc == 0
    assert (tmp_path / "dist" / "ZeroPrint" / "tools" / "cloudflared.exe").is_file()

    # Missing _internal/ fails validation cleanly
    def _incomplete_pyinstaller(cmd, cwd=None, check=False):
        return MagicMock(returncode=0)

    broken_root = tmp_path / "broken"
    broken_root.mkdir()
    with (
        patch("scripts.build_exe.verify_packaging_layout", return_value=fake_report),
        patch("subprocess.run", side_effect=_incomplete_pyinstaller),
    ):
        assert run_build(verify_only=False, project_root=broken_root) == 1


def test_zeroprint_spec_excludes_and_datas_filter_preserve_core_pymupdf() -> None:
    """ZeroPrint.spec excludes R2 modules and filters pymupdf/layout, mupdf-devel, and cloudflared datas."""
    spec_text = (PROJECT_ROOT / "ZeroPrint.spec").read_text(encoding="utf-8")
    tree = ast.parse(spec_text)

    excludes_list: list[str] = []
    excluded_prefixes: list[str] = []
    keep_fn_code = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == "a"
                    and isinstance(node.value, ast.Call)
                ):
                    for kw in node.value.keywords:
                        if kw.arg == "excludes" and isinstance(kw.value, ast.List):
                            excludes_list = [
                                elt.value
                                for elt in kw.value.elts
                                if isinstance(elt, ast.Constant)
                                and isinstance(elt.value, str)
                            ]
                if (
                    isinstance(target, ast.Name)
                    and target.id == "_EXCLUDED_TOC_PREFIXES"
                    and isinstance(node.value, ast.Tuple)
                ):
                    excluded_prefixes = [
                        elt.value
                        for elt in node.value.elts
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                    ]
        if isinstance(node, ast.FunctionDef) and node.name == "_keep_toc_entry":
            keep_fn_code = node

    expected_excludes = {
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
    }
    assert expected_excludes.issubset(set(excludes_list))
    assert "opentelemetry" not in excludes_list
    assert set(excluded_prefixes) >= {
        "pymupdf/layout/",
        "pymupdf/mupdf-devel/",
        "tools/cloudflared",
    }
    assert keep_fn_code is not None
    assert (
        "a.datas[:] = [entry for entry in a.datas if _keep_toc_entry(entry)]"
        in spec_text
    )
    assert (
        "a.binaries[:] = [entry for entry in a.binaries if _keep_toc_entry(entry)]"
        in spec_text
    )


def test_kiosk_desktop_no_top_level_uvicorn_import() -> None:
    """uvicorn must not be imported at module top level in kiosk_desktop.py (only inside run_server)."""
    source = (PROJECT_ROOT / "kiosk_desktop.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in tree.body:
        if isinstance(node, ast.Import):
            imported = [alias.name for alias in node.names]
            assert "uvicorn" not in imported
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "uvicorn"

    run_server_fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_server"
    )
    assert any(
        isinstance(child, ast.Import)
        and any(alias.name == "uvicorn" for alias in child.names)
        for child in ast.walk(run_server_fn)
    )

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, kiosk_desktop; assert 'uvicorn' not in sys.modules",
        ],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_kiosk_desktop_is_port_in_use_uses_50ms_timeout_and_fast_closed_probe() -> None:
    """is_port_in_use defaults to 50 ms timeout and returns quickly on closed loopback ports."""
    sig = inspect.signature(kiosk_desktop.is_port_in_use)
    assert sig.parameters["timeout"].default == pytest.approx(0.05)

    with patch("socket.create_connection", side_effect=TimeoutError) as mock_conn:
        assert kiosk_desktop.is_port_in_use("127.0.0.1", 59998) is False
        mock_conn.assert_called_once_with(("127.0.0.1", 59998), timeout=0.05)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        unused_port = s.getsockname()[1]

    started = time.perf_counter()
    result = kiosk_desktop.is_port_in_use("127.0.0.1", unused_port)
    elapsed = time.perf_counter() - started
    assert result is False
    assert elapsed < 0.5


def test_kiosk_desktop_main_skips_health_check_when_port_closed(monkeypatch) -> None:
    """When TCP port 8000 is closed, main() skips the 1.0s /api/health HTTP request."""
    monkeypatch.setattr(sys, "argv", ["kiosk_desktop.py", "--silent"])
    mock_mutex = MagicMock()
    mock_mutex.acquire.return_value = True

    with (
        patch("kiosk_desktop.is_port_in_use", return_value=False) as mock_port,
        patch("kiosk_desktop.is_zeroprint_running") as mock_health,
        patch("kiosk_desktop.SingleInstanceMutex", return_value=mock_mutex),
        patch("kiosk_desktop.run_server") as mock_run_server,
    ):
        kiosk_desktop.main()

    mock_port.assert_called_once_with("127.0.0.1", kiosk_desktop.PORT)
    mock_health.assert_not_called()
    mock_run_server.assert_called_once_with()
    mock_mutex.release.assert_called_once()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Named Mutex test")
def test_single_instance_mutex_real_win32_contention_and_release() -> None:
    """SingleInstanceMutex blocks concurrent launches from another thread and releases cleanly."""
    mutex_name = f"Local\\ZeroPrint_Test_{uuid.uuid4().hex}"
    m1 = kiosk_desktop.SingleInstanceMutex(name=mutex_name)
    assert m1.acquire() is True

    thread_results: list[bool] = []

    def _worker() -> None:
        m2 = kiosk_desktop.SingleInstanceMutex(name=mutex_name)
        acquired = m2.acquire()
        thread_results.append(acquired)
        m2.release()

    try:
        t = threading.Thread(target=_worker)
        t.start()
        t.join(timeout=5.0)
        assert thread_results == [False]
    finally:
        m1.release()

    m3 = kiosk_desktop.SingleInstanceMutex(name=mutex_name)
    assert m3.acquire() is True
    m3.release()


def test_single_instance_mutex_recovers_on_wait_abandoned(monkeypatch) -> None:
    """SingleInstanceMutex acquires ownership when prior holder crashed (WAIT_ABANDONED)."""
    monkeypatch.setattr(sys, "platform", "win32")
    mock_kernel32 = MagicMock()
    mock_kernel32.CreateMutexW.return_value = 0x1234
    mock_kernel32.WaitForSingleObject.return_value = kiosk_desktop._WAIT_ABANDONED

    with patch("ctypes.WinDLL", return_value=mock_kernel32):
        mutex = kiosk_desktop.SingleInstanceMutex(name="Local\\TestAbandoned")
        assert mutex.acquire() is True
        mutex.release()

    mock_kernel32.ReleaseMutex.assert_called_once_with(0x1234)
    mock_kernel32.CloseHandle.assert_called_once_with(0x1234)


def test_kiosk_desktop_main_suppresses_duplicate_click_when_mutex_held(
    monkeypatch,
) -> None:
    """main() exits cleanly without starting server or browser when mutex is held by another boot."""
    monkeypatch.setattr(sys, "argv", ["kiosk_desktop.py"])
    mock_mutex = MagicMock()
    mock_mutex.acquire.return_value = False

    with (
        patch("kiosk_desktop.is_port_in_use", return_value=False),
        patch("kiosk_desktop.is_zeroprint_running", return_value=False),
        patch("kiosk_desktop.SingleInstanceMutex", return_value=mock_mutex),
        patch("kiosk_desktop.launch_app_browser") as mock_browser,
        patch("kiosk_desktop.run_server") as mock_run_server,
    ):
        kiosk_desktop.main()

    mock_run_server.assert_not_called()
    mock_browser.assert_not_called()
    mock_mutex.release.assert_not_called()


def test_kiosk_desktop_main_launches_browser_via_ready_signal_without_wait_for_server(
    monkeypatch,
) -> None:
    """main() opens browser via run_server(on_ready=...) without polling wait_for_server()."""
    monkeypatch.setattr(sys, "argv", ["kiosk_desktop.py"])
    monkeypatch.setitem(sys.modules, "webview", None)

    mock_mutex = MagicMock()
    mock_mutex.acquire.return_value = True
    browser_called = threading.Event()

    def _fake_browser(url: str) -> None:
        browser_called.set()

    def _fake_run_server(*, on_ready=None, ready_event=None) -> None:
        assert on_ready is not None
        assert not browser_called.is_set()
        on_ready()
        assert browser_called.wait(timeout=2.0)

    with (
        patch("kiosk_desktop.is_port_in_use", return_value=False),
        patch("kiosk_desktop.SingleInstanceMutex", return_value=mock_mutex),
        patch("kiosk_desktop.wait_for_server") as mock_wait,
        patch(
            "kiosk_desktop.launch_app_browser", side_effect=_fake_browser
        ) as mock_browser,
        patch("kiosk_desktop.run_server", side_effect=_fake_run_server),
    ):
        kiosk_desktop.main()

    mock_wait.assert_not_called()
    mock_browser.assert_called_once_with(kiosk_desktop.KIOSK_URL)
    mock_mutex.release.assert_called_once()


def test_run_server_signals_ready_only_when_started_and_sets_frozen_env_defaults(
    monkeypatch, tmp_path: Path
) -> None:
    """run_server triggers ready_event/on_ready only if server.started is True and sets frozen DB/SNMP defaults."""
    import types

    import uvicorn

    monkeypatch.delenv("ZEROPRINT_DB_PATH", raising=False)
    monkeypatch.delenv("ZEROPRINT_SNMP_CONFIG_PATH", raising=False)
    fake_exe = tmp_path / "ZeroPrint" / "ZeroPrint.exe"
    fake_exe.parent.mkdir(parents=True, exist_ok=True)
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    fake_server_main = types.ModuleType("server.main")
    fake_server_main.app = object()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "server.main", fake_server_main)

    started_flag = True

    class _FakeServer:
        def __init__(self, config) -> None:
            self.config = config
            self.started = False

        async def startup(self, sockets=None) -> None:
            self.started = started_flag

        def run(self) -> None:
            asyncio.run(self.startup())

    ready_event = threading.Event()
    on_ready = MagicMock()

    with (
        patch.object(uvicorn, "Config", side_effect=lambda *a, **kw: MagicMock()),
        patch.object(uvicorn, "Server", _FakeServer),
    ):
        kiosk_desktop.run_server(ready_event=ready_event, on_ready=on_ready)

    assert ready_event.is_set()
    on_ready.assert_called_once()
    assert (
        Path(kiosk_desktop.os.environ["ZEROPRINT_DB_PATH"])
        == fake_exe.parent.resolve() / "data" / "zeroprint.db"
    )
    assert (
        Path(kiosk_desktop.os.environ["ZEROPRINT_SNMP_CONFIG_PATH"])
        == fake_exe.parent.resolve() / "data" / "snmp_config.json"
    )

    # When startup does not succeed (started=False), signals must NOT fire and exit code is 3
    started_flag = False
    ready_event2 = threading.Event()
    on_ready2 = MagicMock()
    with (
        patch.object(uvicorn, "Config", side_effect=lambda *a, **kw: MagicMock()),
        patch.object(uvicorn, "Server", _FakeServer),
        pytest.raises(SystemExit) as exc_info,
    ):
        kiosk_desktop.run_server(ready_event=ready_event2, on_ready=on_ready2)

    assert exc_info.value.code == 3
    assert not ready_event2.is_set()
    on_ready2.assert_not_called()


def test_kiosk_frontend_uses_system_font_and_parallel_bootstrap() -> None:
    """R3: client/kiosk/index.html uses system fonts (no Google Fonts) and app.js parallelizes startup."""
    kiosk_html = (PROJECT_ROOT / "client" / "kiosk" / "index.html").read_text(
        encoding="utf-8"
    )
    assert "fonts.googleapis.com" not in kiosk_html
    assert "fonts.gstatic.com" not in kiosk_html

    app_js = (PROJECT_ROOT / "client" / "kiosk" / "js" / "app.js").read_text(
        encoding="utf-8"
    )
    bootstrap_marker = 'window.addEventListener("DOMContentLoaded"'
    idx = app_js.index(bootstrap_marker)
    bootstrap_slice = app_js[idx : idx + 500]
    assert "loadPosStats();" in bootstrap_slice
    assert "connectWebSocket();" in bootstrap_slice
    assert "Promise.allSettled([" in bootstrap_slice
    assert bootstrap_slice.index("connectWebSocket();") < bootstrap_slice.index(
        "Promise.allSettled(["
    )
    assert "fetchQR().finally(() => startQRCountdown())" in bootstrap_slice
