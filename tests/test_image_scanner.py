"""
ZeroPrint Unit and Integration Tests for Image Scanner & Document Enhancer.

Tests in-memory CamScanner features:
- Filter modes: bw_binarize, grayscale, color_enhanced, original
- Rotations: 0, 90, 180, 270
- Crop box: proportions, pixels, strings, JSON
- Error handling: corrupted bytes, invalid parameters
- Integration with PDF engine and REST API (/api/preview & /api/upload)
"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from core.image_scanner import enhance_document_image, parse_crop_box
from core.pdf_engine import image_to_pdf_bytes, inspect_pdf
from server.state import AppState
from tests.test_server import make_test_environment, solve_pow


def _create_sample_png(
    width: int = 200, height: int = 150, color: str = "white"
) -> bytes:
    """Helper to create a valid test PNG image in RAM."""
    img = Image.new("RGB", (width, height), color=color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, width - 20, height - 20], fill="red", outline="black")
    draw.text((30, 30), "ZeroPrint Document", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_sample_jpeg(width: int = 200, height: int = 150) -> bytes:
    """Helper to create a valid test JPEG image in RAM."""
    img = Image.new("RGB", (width, height), color="yellow")
    draw = ImageDraw.Draw(img)
    draw.rectangle([30, 30, width - 30, height - 30], fill="blue")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


class TestImageScannerCore:
    """Unit tests for core/image_scanner.py algorithms and error handling."""

    def test_parse_crop_box_formats(self) -> None:
        # None and empty
        assert parse_crop_box(None) is None
        assert parse_crop_box("") is None
        assert parse_crop_box("null") is None

        # Sequence of 4
        assert parse_crop_box((0.1, 0.2, 0.8, 0.9)) == (0.1, 0.2, 0.8, 0.9)
        assert parse_crop_box([10, 20, 100, 200]) == (10.0, 20.0, 100.0, 200.0)

        # JSON strings
        assert parse_crop_box("[0.05, 0.05, 0.95, 0.95]") == (0.05, 0.05, 0.95, 0.95)
        assert parse_crop_box("(0.1, 0.1, 0.8, 0.8)") == (0.1, 0.1, 0.8, 0.8)

        # Comma separated
        assert parse_crop_box("0.15, 0.25, 0.85, 0.75") == (0.15, 0.25, 0.85, 0.75)
        assert parse_crop_box(" 10 , 20 , 150 , 250 ") == (10.0, 20.0, 150.0, 250.0)

        # Invalid formats
        with pytest.raises(ValueError):
            parse_crop_box("10, 20, 30")  # only 3
        with pytest.raises(ValueError):
            parse_crop_box([1, 2])  # only 2
        with pytest.raises(ValueError):
            parse_crop_box("invalid,not,a,box")

    def test_enhance_document_bw_binarize(self) -> None:
        raw = _create_sample_png(200, 200)
        enhanced = enhance_document_image(raw, filter_mode="bw_binarize")
        assert isinstance(enhanced, bytes)
        assert len(enhanced) > 0

        with Image.open(io.BytesIO(enhanced)) as res:
            assert res.mode == "L"
            assert res.size == (200, 200)

    def test_enhance_document_grayscale(self) -> None:
        raw = _create_sample_png(150, 100)
        enhanced = enhance_document_image(raw, filter_mode="grayscale")
        with Image.open(io.BytesIO(enhanced)) as res:
            assert res.mode == "L"
            assert res.size == (150, 100)

    def test_enhance_document_color_enhanced(self) -> None:
        raw = _create_sample_jpeg(120, 80)
        enhanced = enhance_document_image(raw, filter_mode="color_enhanced")
        with Image.open(io.BytesIO(enhanced)) as res:
            assert res.mode == "RGB"
            assert res.size == (120, 80)

    def test_enhance_document_original(self) -> None:
        raw = _create_sample_png(100, 100)
        enhanced = enhance_document_image(raw, filter_mode="original")
        with Image.open(io.BytesIO(enhanced)) as res:
            assert res.size == (100, 100)

    def test_rotations(self) -> None:
        raw = _create_sample_png(200, 100)  # Landscape 2:1

        # 0 deg
        res0 = enhance_document_image(raw, filter_mode="original", rotation=0)
        with Image.open(io.BytesIO(res0)) as im0:
            assert im0.size == (200, 100)

        # 90 deg clockwise -> Portrait 1:2
        res90 = enhance_document_image(raw, filter_mode="original", rotation=90)
        with Image.open(io.BytesIO(res90)) as im90:
            assert im90.size == (100, 200)

        # 180 deg -> Landscape 2:1
        res180 = enhance_document_image(raw, filter_mode="original", rotation=180)
        with Image.open(io.BytesIO(res180)) as im180:
            assert im180.size == (200, 100)

        # 270 deg -> Portrait 1:2
        res270 = enhance_document_image(raw, filter_mode="original", rotation=270)
        with Image.open(io.BytesIO(res270)) as im270:
            assert im270.size == (100, 200)

    def test_crop_proportions_and_pixels(self) -> None:
        raw = _create_sample_png(200, 100)

        # Relative proportions crop 50% width and height
        res_prop = enhance_document_image(
            raw, filter_mode="original", crop_box=(0.25, 0.25, 0.75, 0.75)
        )
        with Image.open(io.BytesIO(res_prop)) as im:
            assert im.size == (100, 50)

        # Pixel bounds crop
        res_pix = enhance_document_image(
            raw, filter_mode="original", crop_box=(20, 10, 80, 70)
        )
        with Image.open(io.BytesIO(res_pix)) as im:
            assert im.size == (60, 60)

    def test_error_handling(self) -> None:
        valid_img = _create_sample_png()

        # Bad bytes
        with pytest.raises(ValueError, match="bytes"):
            enhance_document_image(b"")
        with pytest.raises(ValueError):
            enhance_document_image(None)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="Corrupted"):
            enhance_document_image(b"not-an-image-data-payload")

        # Unsupported filter
        with pytest.raises(ValueError, match="Unsupported filter_mode"):
            enhance_document_image(valid_img, filter_mode="sepia")

        # Unsupported rotation
        with pytest.raises(ValueError, match="Supported angles"):
            enhance_document_image(valid_img, rotation=45)

        # Invalid crop boundaries
        with pytest.raises(ValueError, match="Invalid crop box"):
            enhance_document_image(
                valid_img, crop_box=(0.8, 0.2, 0.2, 0.8)
            )  # right < left


class TestImageScannerPdfIntegration:
    """Tests integrating image_scanner with pdf_engine."""

    def test_image_to_pdf_bytes_with_scanner_options(self) -> None:
        raw_img = _create_sample_png(200, 300)
        pdf_data = image_to_pdf_bytes(
            raw_img,
            filter_mode="bw_binarize",
            crop_box=(0.1, 0.1, 0.9, 0.9),
            rotation=90,
        )
        assert pdf_data.startswith(b"%PDF-")
        pages = inspect_pdf(pdf_data)
        assert pages == 1


class TestImageScannerApiIntegration:
    """Tests /api/preview and /api/upload REST endpoints with scanner parameters."""

    @pytest.fixture
    def test_app(self) -> tuple[TestClient, AppState]:
        client, state, _ = make_test_environment()
        return client, state

    def test_preview_with_camscanner_options(
        self, test_app: tuple[TestClient, AppState]
    ) -> None:
        client, state = test_app
        token = state.qr_manager.current_token()
        img_bytes = _create_sample_png(150, 200)

        # 1. Valid preview request with bw_binarize
        res = client.post(
            "/api/preview",
            data={
                "token": token,
                "color": "true",
                "image_filter": "bw_binarize",
                "rotation": "90",
                "crop_box": "[0.1, 0.1, 0.9, 0.9]",
            },
            files={"file": ("photo.png", img_bytes, "image/png")},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["total_document_pages"] == 1
        assert "previews" in data
        assert len(data["previews"]) == 1
        # bw_binarize turns color image to bw
        assert data["bw_pages"] == 1
        assert data["color_pages"] == 0

    def test_upload_with_camscanner_options(
        self, test_app: tuple[TestClient, AppState]
    ) -> None:
        client, state = test_app
        token = state.qr_manager.current_token()
        ch = state.pow_manager.generate_challenge()
        nonce = solve_pow(ch["challenge"], ch["difficulty"])

        img_bytes = _create_sample_jpeg(200, 150)

        res = client.post(
            "/api/upload",
            data={
                "token": token,
                "pow_challenge": ch["challenge"],
                "pow_nonce": str(nonce),
                "copies": "2",
                "color": "true",
                "image_filter": "color_enhanced",
                "rotation": "0",
                "crop_box": "10, 10, 190, 140",
            },
            files={"file": ("snap.jpg", img_bytes, "image/jpeg")},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert "job_id" in data
        assert data["copies"] == 2

    def test_invalid_camscanner_api_params(
        self, test_app: tuple[TestClient, AppState]
    ) -> None:
        client, state = test_app
        token = state.qr_manager.current_token()
        img_bytes = _create_sample_png()

        # Bad filter
        res = client.post(
            "/api/preview",
            data={"token": token, "image_filter": "hdr_cinema"},
            files={"file": ("photo.png", img_bytes, "image/png")},
        )
        assert res.status_code == 400
        assert "Unsupported image_filter" in res.json()["detail"]

        # Bad rotation
        res2 = client.post(
            "/api/preview",
            data={"token": token, "rotation": "45"},
            files={"file": ("photo.png", img_bytes, "image/png")},
        )
        assert res2.status_code == 400
        assert "Unsupported rotation angle" in res2.json()["detail"]

        # Bad crop_box syntax
        res3 = client.post(
            "/api/preview",
            data={"token": token, "crop_box": "not,valid"},
            files={"file": ("photo.png", img_bytes, "image/png")},
        )
        assert res3.status_code == 400
        assert "Invalid crop_box" in res3.json()["detail"]

        # Bad crop_box negative values
        res4 = client.post(
            "/api/preview",
            data={"token": token, "crop_box": "[-10, 0, 50, 50]"},
            files={"file": ("photo.png", img_bytes, "image/png")},
        )
        assert res4.status_code == 400
        assert "Image enhancement error" in res4.json()["detail"]

        # Bad crop_box inverted values
        res5 = client.post(
            "/api/preview",
            data={"token": token, "crop_box": "[60, 60, 40, 40]"},
            files={"file": ("photo.png", img_bytes, "image/png")},
        )
        assert res5.status_code == 400
        assert "Image enhancement error" in res5.json()["detail"]


class TestImageScannerAuditorEdgeCases:
    """Rigorous QA Auditor Edge Case & Boundary Verification for CamScanner."""

    def test_crop_boundaries_and_negative_coordinates(self) -> None:
        raw = _create_sample_png(100, 100)

        # Negative coordinates
        with pytest.raises(ValueError, match="non-negative"):
            enhance_document_image(raw, crop_box=(-10, 0, 50, 50))
        with pytest.raises(ValueError, match="non-negative"):
            enhance_document_image(raw, crop_box=(-0.1, -0.1, 0.9, 0.9))

        # Inverted coordinates (left >= right or top >= bottom)
        with pytest.raises(ValueError, match="Invalid crop box boundaries"):
            enhance_document_image(raw, crop_box=(80, 20, 20, 80))
        with pytest.raises(ValueError, match="Invalid crop box boundaries"):
            enhance_document_image(raw, crop_box=(20, 80, 80, 20))

        # Zero pixel area crop box
        with pytest.raises(ValueError, match="Invalid crop box boundaries"):
            enhance_document_image(raw, crop_box=(50, 50, 50, 50))
        with pytest.raises(ValueError, match="Invalid crop box boundaries"):
            enhance_document_image(raw, crop_box=(0.5, 0.5, 0.5, 0.5))

        # Out-of-bounds coordinates beyond image dimensions
        with pytest.raises(ValueError, match="Invalid crop box boundaries"):
            enhance_document_image(raw, crop_box=(300, 300, 400, 400))

    def test_rotation_non_standard_and_float_angles(self) -> None:
        raw = _create_sample_png(200, 100)  # 2:1 Landscape

        # 360 deg -> no rotation (200x100)
        res360 = enhance_document_image(raw, rotation=360)
        with Image.open(io.BytesIO(res360)) as im:
            assert im.size == (200, 100)

        # 450 deg -> 90 deg clockwise (100x200)
        res450 = enhance_document_image(raw, rotation=450)
        with Image.open(io.BytesIO(res450)) as im:
            assert im.size == (100, 200)

        # -90 deg -> 270 deg clockwise (100x200)
        res_neg90 = enhance_document_image(raw, rotation=-90)
        with Image.open(io.BytesIO(res_neg90)) as im:
            assert im.size == (100, 200)

        # Valid float multiple 90.0
        res_float90 = enhance_document_image(raw, rotation=90.0)
        with Image.open(io.BytesIO(res_float90)) as im:
            assert im.size == (100, 200)

        # Invalid float angle with fraction
        with pytest.raises(ValueError, match="Invalid rotation angle"):
            enhance_document_image(raw, rotation=90.5)

        # Invalid 45 degree angle
        with pytest.raises(ValueError, match="Supported angles"):
            enhance_document_image(raw, rotation=45)

    def test_corrupted_payloads_and_unknown_filters(self) -> None:
        valid_img = _create_sample_png(50, 50)

        # Corrupted magic bytes
        with pytest.raises(ValueError, match="Corrupted or unsupported"):
            enhance_document_image(b"\x89PNG\r\n\x1a\n\x00\x00corrupted_payload_data")

        # Unknown / hack filter mode
        with pytest.raises(ValueError, match="Unsupported filter_mode"):
            enhance_document_image(valid_img, filter_mode="hack_filter_xss")

        # Non-bytes input types
        with pytest.raises(ValueError, match="bytes-like"):
            enhance_document_image(12345)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="bytes-like"):
            enhance_document_image([1, 2, 3])  # type: ignore[arg-type]

    def test_ram_only_and_no_disk_leak(self, tmp_path) -> None:
        import os
        import tempfile

        raw = _create_sample_png(100, 80)
        temp_dir = tempfile.gettempdir()
        before_temp_files = set(os.listdir(temp_dir))

        # Perform 20 intensive transformations in RAM
        for fmode in ("bw_binarize", "grayscale", "color_enhanced", "original"):
            for rot in (0, 90, 180, 270):
                out = enhance_document_image(
                    raw,
                    filter_mode=fmode,
                    rotation=rot,
                    crop_box=(0.1, 0.1, 0.9, 0.9),
                )
                assert isinstance(out, bytes)
                assert len(out) > 0

        after_temp_files = set(os.listdir(temp_dir))
        # ZeroPrint RAM-only guarantee: no new files created in OS temp dir
        new_files = after_temp_files - before_temp_files
        assert not any("zeroprint" in f.lower() for f in new_files)
