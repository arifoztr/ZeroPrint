"""Unit and integration tests for Phase 2 ID Card 2-in-1 Dual-Side Compositor."""

from __future__ import annotations

import base64
import io
import json
from typing import Any

import pymupdf
from PIL import Image, ImageDraw
from pypdf import PdfWriter

from core.image_scanner import (
    A4_HEIGHT_PT,
    A4_WIDTH_PT,
    ID_CARD_HEIGHT_PT,
    ID_CARD_WIDTH_PT,
    compose_id_card_pdf_in_ram,
)
from server.state import reset_state
from tests.test_server_bundle_and_routing import _setup_env, _solve_pow


def _make_card_png(
    width: int = 856,
    height: int = 540,
    bg_color: str = "white",
    accent_color: str = "navy",
    label: str = "TC KIMLIK",
) -> bytes:
    """Create a synthetic ID card PNG image strictly in RAM."""
    img = Image.new("RGB", (width, height), color=bg_color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([16, 16, width - 16, height - 16], outline=accent_color, width=6)
    draw.rectangle([36, 40, 160, 180], fill=accent_color)
    draw.text((190, 50), label, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_card_jpeg(width: int = 856, height: int = 540) -> bytes:
    """Create a synthetic ID card JPEG image strictly in RAM."""
    img = Image.new("RGB", (width, height), color=(240, 245, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, width - 20, height - 20], outline="darkred", width=5)
    draw.ellipse([50, 60, 160, 170], fill="teal")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _make_pdf_bytes(num_pages: int = 2) -> bytes:
    """Create minimal valid PDF bytes in RAM."""
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _auth_fields(client: Any, state: Any) -> dict[str, str]:
    """Obtain fresh QR token and solved PoW fields from test server."""
    token = state.qr_manager.current_token()
    ch = client.get("/api/challenge").json()
    nonce = _solve_pow(ch["challenge"], ch["difficulty"])
    return {
        "token": token,
        "pow_challenge": ch["challenge"],
        "pow_nonce": nonce,
    }


class TestIdCardCompositorCore:
    """Unit tests for core/image_scanner.compose_id_card_pdf_in_ram."""

    def test_dual_side_exact_a4_geometry_and_non_overlapping_slots(self) -> None:
        front = _make_card_png(856, 540, label="FRONT")
        back = _make_card_jpeg(856, 540)

        pdf_bytes = compose_id_card_pdf_in_ram(
            front,
            back,
            image_filter="bw_binarize",
        )
        assert pdf_bytes.startswith(b"%PDF-")

        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            assert len(doc) == 1
            page = doc[0]
            assert abs(page.rect.width - A4_WIDTH_PT) < 0.1
            assert abs(page.rect.height - A4_HEIGHT_PT) < 0.1

            infos = sorted(page.get_image_info(xrefs=True), key=lambda x: x["bbox"][1])
            assert len(infos) == 2

            front_bbox = pymupdf.Rect(infos[0]["bbox"])
            back_bbox = pymupdf.Rect(infos[1]["bbox"])

            assert front_bbox.width <= ID_CARD_WIDTH_PT + 0.25
            assert front_bbox.height <= ID_CARD_HEIGHT_PT + 0.25
            assert back_bbox.width <= ID_CARD_WIDTH_PT + 0.25
            assert back_bbox.height <= ID_CARD_HEIGHT_PT + 0.25

            # Front is strictly above back with ~25mm gap and zero overlap
            assert front_bbox.y1 < back_bbox.y0
            assert (back_bbox.y0 - front_bbox.y1) >= 60.0

            # Horizontally centered on A4 width
            assert abs((front_bbox.x0 + front_bbox.x1) / 2.0 - A4_WIDTH_PT / 2.0) < 1.0
            assert abs((back_bbox.x0 + back_bbox.x1) / 2.0 - A4_WIDTH_PT / 2.0) < 1.0

            # Subtle 0.5pt card border frames drawn around both slots
            drawings = page.get_drawings()
            assert len(drawings) >= 2
        finally:
            doc.close()

    def test_portrait_phone_capture_auto_rotates_to_landscape(self) -> None:
        portrait_front = _make_card_png(600, 1000, label="PORTRAIT")

        pdf_auto = compose_id_card_pdf_in_ram(
            portrait_front,
            None,
            image_filter="original",
            auto_landscape=True,
        )
        doc = pymupdf.open(stream=pdf_auto, filetype="pdf")
        try:
            assert len(doc) == 1
            infos = doc[0].get_image_info(xrefs=True)
            assert len(infos) == 1
            bbox = pymupdf.Rect(infos[0]["bbox"])
            # Auto-rotated to landscape: placed width > height and fits 85.6 x 54 mm
            assert bbox.width > bbox.height
            assert bbox.width <= ID_CARD_WIDTH_PT + 0.25
            assert bbox.height <= ID_CARD_HEIGHT_PT + 0.25
        finally:
            doc.close()

        # When auto_landscape=False, portrait aspect ratio is preserved
        pdf_no_auto = compose_id_card_pdf_in_ram(
            portrait_front,
            None,
            image_filter="original",
            auto_landscape=False,
        )
        doc_no = pymupdf.open(stream=pdf_no_auto, filetype="pdf")
        try:
            infos_no = doc_no[0].get_image_info(xrefs=True)
            bbox_no = pymupdf.Rect(infos_no[0]["bbox"])
            assert bbox_no.height > bbox_no.width
            assert bbox_no.height <= ID_CARD_HEIGHT_PT + 0.25
        finally:
            doc_no.close()

    def test_single_sided_id_card_composes_cleanly(self) -> None:
        front = _make_card_png(856, 540, label="ONLY_FRONT")
        pdf_bytes = compose_id_card_pdf_in_ram(front, back_bytes=None)

        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            assert len(doc) == 1
            infos = doc[0].get_image_info(xrefs=True)
            assert len(infos) == 1
            bbox = pymupdf.Rect(infos[0]["bbox"])
            assert bbox.y0 >= 154.0
            assert bbox.y1 <= 156.0 + ID_CARD_HEIGHT_PT
        finally:
            doc.close()


class TestIdCardApiIntegration:
    """Integration tests for /api/preview and /api/upload in id_card_2in1 mode."""

    def teardown_method(self) -> None:
        reset_state()

    def test_preview_id_card_2in1_with_front_and_back(self) -> None:
        client, state, _ = _setup_env()
        front = _make_card_png(856, 540, accent_color="red", label="ON")
        back = _make_card_jpeg(600, 1000)

        res = client.post(
            "/api/preview",
            files=[
                ("file", ("front.png", front, "image/png")),
                ("back_file", ("back.jpg", back, "image/jpeg")),
            ],
            data={
                "token": state.qr_manager.current_token(),
                "layout_mode": "id_card_2in1",
                "image_filter": "color_enhanced",
                "color": "true",
                "duplex": "true",  # Must be forced to False for ID card sheet
                "nup": "4",  # Must be forced to 1
                "orientation": "landscape",  # Must be forced to portrait
                "back_rotation": "90",
                "back_crop_box": "0.05,0.05,0.95,0.95",
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total_document_pages"] == 1
        assert body["total_faces"] == 1
        assert body["total_sheets"] == 1
        assert body["paper_size"] == "A4"
        assert body["orientation"] == "portrait"
        assert body["nup"] == 1
        assert body["duplex"] is False
        assert body["color_pages"] == 1
        assert body["bw_pages"] == 0
        assert len(body["previews"]) == 1
        thumb_b64 = body["previews"][0]["image_base64"]
        assert thumb_b64
        assert base64.b64decode(thumb_b64).startswith(b"\x89PNG\r\n\x1a\n")

        # Respect color="bw" even when image_filter="color_enhanced"
        res_bw = client.post(
            "/api/preview",
            files=[("file", ("front.png", front, "image/png"))],
            data={
                "token": state.qr_manager.current_token(),
                "layout_mode": "id_card_2in1",
                "image_filter": "color_enhanced",
                "color": "bw",
            },
        )
        assert res_bw.status_code == 200, res_bw.text
        bw_body = res_bw.json()
        assert bw_body["total_document_pages"] == 1
        assert bw_body["total_sheets"] == 1
        assert bw_body["color_pages"] == 0
        assert bw_body["bw_pages"] == 1

    def test_upload_id_card_group_pair_creates_single_print_job(self) -> None:
        client, state, _ = _setup_env()
        front = _make_card_png(856, 540, accent_color="blue", label="FRONT")
        back = _make_card_jpeg(856, 540)

        file_settings = [
            {
                "layout_mode": "id_card_2in1",
                "id_card_group": "id-pair-1",
                "id_card_side": "front",
                "image_filter": "bw_binarize",
                "copies": 3,
                "color": "bw",
                "duplex": True,  # Should be forced False
                "nup": 2,  # Should be forced 1
                "rotation": 0,
            },
            {
                "layout_mode": "id_card_2in1",
                "id_card_group": "id-pair-1",
                "id_card_side": "back",
                "rotation": 180,
                "crop_box": [0.02, 0.02, 0.98, 0.98],
            },
        ]

        auth = _auth_fields(client, state)
        res = client.post(
            "/api/upload",
            files=[
                ("files", ("id_front.png", front, "image/png")),
                ("files", ("id_back.jpg", back, "image/jpeg")),
            ],
            data={
                **auth,
                "file_settings": json.dumps(file_settings),
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["pages"] == 1
        assert body["total_sheets"] == 1
        assert body["duplex"] is False
        assert body["paper_size"] == "A4"
        assert body["orientation"] == "portrait"
        assert body["nup"] == 1
        assert body["copies"] == 3
        assert body["color"] is False
        assert "jobs" not in body

        jobs = state.store.list_jobs()
        assert len(jobs) == 1
        job = jobs[0]
        assert job.filename == "Kimlik_Fotokopisi.pdf"
        assert job.pages == 1
        assert job.duplex is False
        assert job.copies == 3
        assert job.paper_size == "A4"
        assert job.orientation == "portrait"
        assert job.nup == 1

    def test_upload_mixed_bundle_with_normal_pdf_and_id_card_pair(self) -> None:
        client, state, spooler = _setup_env()
        normal_pdf = _make_pdf_bytes(num_pages=2)
        id_front = _make_card_png(856, 540, label="MIX_F")
        id_back = _make_card_png(856, 540, label="MIX_B")

        file_settings = [
            {
                "layout_mode": "standard",
                "copies": 1,
                "color": False,
                "duplex": True,
            },
            {
                "layout_mode": "id_card_2in1",
                "id_card_group": "kimlik-1",
                "id_card_side": "front",
                "image_filter": "color_enhanced",
                "copies": 2,
                "color": "color",
            },
            {
                "layout_mode": "id_card_2in1",
                "id_card_group": "kimlik-1",
                "id_card_side": "back",
            },
        ]

        auth = _auth_fields(client, state)
        res = client.post(
            "/api/upload",
            files=[
                ("files", ("normal.pdf", normal_pdf, "application/pdf")),
                ("files", ("id_front.png", id_front, "image/png")),
                ("files", ("id_back.png", id_back, "image/png")),
            ],
            data={
                **auth,
                "file_settings": json.dumps(file_settings),
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["bundle_id"]
        assert len(body["jobs"]) == 2
        assert [j["filename"] for j in body["jobs"]] == [
            "normal.pdf",
            "Kimlik_Fotokopisi.pdf",
        ]
        assert body["jobs"][0]["pages"] == 2
        assert body["jobs"][1]["pages"] == 1
        assert body["jobs"][1]["duplex"] is False
        assert body["jobs"][1]["copies"] == 2
        assert body["jobs"][1]["color"] is True
        assert body["jobs"][0]["tag"] == body["jobs"][1]["tag"]
        assert body["jobs"][0]["bundle_id"] == body["jobs"][1]["bundle_id"]

        # Verify bundle can be printed end-to-end
        bundle_id = body["bundle_id"]
        print_res = client.post(f"/api/bundles/{bundle_id}/print")
        assert print_res.status_code == 200, print_res.text
        assert print_res.json()["printed_count"] == 2
        assert len(spooler.printed_pdf_jobs) == 3  # 1 copy normal + 2 copies ID card
        assert state.store.list_jobs() == []

    def test_upload_top_level_layout_mode_fallback(self) -> None:
        client, state, _ = _setup_env()
        front = _make_card_png(600, 1000, label="FALLBACK_F")
        back = _make_card_jpeg(856, 540)

        auth = _auth_fields(client, state)
        res = client.post(
            "/api/upload",
            files=[
                ("files", ("front.png", front, "image/png")),
                ("files", ("back.jpg", back, "image/jpeg")),
            ],
            data={
                **auth,
                "layout_mode": "id_card_2in1",
                "image_filter": "bw_binarize",
                "copies": "2",
                "color": "false",
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["pages"] == 1
        assert body["total_sheets"] == 1
        assert body["duplex"] is False
        assert body["copies"] == 2
        jobs = state.store.list_jobs()
        assert len(jobs) == 1
        assert jobs[0].filename == "Kimlik_Fotokopisi.pdf"

    def test_rejects_non_image_files_and_invalid_groups_with_quota_rollback(
        self,
    ) -> None:
        client, state, _ = _setup_env(max_active=1)
        pdf_bytes = _make_pdf_bytes(1)
        fake_exe_jpg = b"MZ\x90\x00" + b"\x00" * 64
        valid_png = _make_card_png(856, 540)

        # 1. /api/preview rejects PDF in id_card_2in1 mode
        prev_pdf = client.post(
            "/api/preview",
            files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
            data={
                "token": state.qr_manager.current_token(),
                "layout_mode": "id_card_2in1",
            },
        )
        assert prev_pdf.status_code == 400
        assert "JPG/PNG" in prev_pdf.json()["detail"]

        # 2. /api/preview rejects EXE disguised as .jpg in back_file
        prev_exe = client.post(
            "/api/preview",
            files=[
                ("file", ("front.png", valid_png, "image/png")),
                ("back_file", ("evil.jpg", fake_exe_jpg, "image/jpeg")),
            ],
            data={
                "token": state.qr_manager.current_token(),
                "layout_mode": "id_card_2in1",
            },
        )
        assert prev_exe.status_code == 400
        assert "JPG/PNG" in prev_exe.json()["detail"]

        # 3. /api/upload rejects fake .jpg EXE and rolls back quota cleanly
        auth1 = _auth_fields(client, state)
        up_exe = client.post(
            "/api/upload",
            files={"file": ("evil.jpg", fake_exe_jpg, "image/jpeg")},
            data={**auth1, "layout_mode": "id_card_2in1"},
        )
        assert up_exe.status_code == 400
        assert "JPG/PNG" in up_exe.json()["detail"]

        # 4. /api/upload rejects >2 items in same id_card_group
        auth2 = _auth_fields(client, state)
        up_three = client.post(
            "/api/upload",
            files=[
                ("files", ("a.png", valid_png, "image/png")),
                ("files", ("b.png", valid_png, "image/png")),
                ("files", ("c.png", valid_png, "image/png")),
            ],
            data={
                **auth2,
                "file_settings": json.dumps(
                    [
                        {
                            "layout_mode": "id_card_2in1",
                            "id_card_group": "g1",
                            "id_card_side": "front",
                        },
                        {
                            "layout_mode": "id_card_2in1",
                            "id_card_group": "g1",
                            "id_card_side": "back",
                        },
                        {
                            "layout_mode": "id_card_2in1",
                            "id_card_group": "g1",
                            "id_card_side": "back",
                        },
                    ]
                ),
            },
        )
        assert up_three.status_code == 400

        # 5. /api/upload rejects missing front (only back in group)
        auth3 = _auth_fields(client, state)
        up_no_front = client.post(
            "/api/upload",
            files=[("files", ("b.png", valid_png, "image/png"))],
            data={
                **auth3,
                "file_settings": json.dumps(
                    [
                        {
                            "layout_mode": "id_card_2in1",
                            "id_card_group": "g2",
                            "id_card_side": "back",
                        }
                    ]
                ),
            },
        )
        assert up_no_front.status_code == 400

        # 6. Quota slot must still be free after all rejected attempts (max_active=1)
        auth4 = _auth_fields(client, state)
        up_ok = client.post(
            "/api/upload",
            files={"file": ("front.png", valid_png, "image/png")},
            data={**auth4, "layout_mode": "id_card_2in1"},
        )
        assert up_ok.status_code == 200, up_ok.text
