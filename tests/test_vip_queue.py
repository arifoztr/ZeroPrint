"""Unit and integration tests for ZeroPrint Priority / VIP Queue and Kiosk REST API (Step 8)."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from core.memory_store import EphemeralMemoryStore
from server.app import create_app
from server.state import get_state, reset_state
from spooler.win_spooler import PrinterInfo


class MockSpooler:
    """Mock spooler for testing supplies and queue interactions."""

    def __init__(self) -> None:
        self.printers = [
            PrinterInfo(name="DeskJet", is_default=True, status=0, is_ready=True),
        ]
        self.printed_pdf_jobs: list[tuple[str, str, bytes, bool, int, bool]] = []
        self.printed_jobs: list[tuple[str, str, bytes]] = []

    def list_printers(self) -> list[PrinterInfo]:
        return list(self.printers)

    def select_idle_printer(self, preferred: str | None = None) -> str | None:
        return "DeskJet"

    def print_pdf(
        self,
        printer_name: str,
        job_title: str,
        pdf_data: bytes | bytearray,
        color: bool = False,
        dpi: int = 200,
        duplex: bool = False,
    ) -> None:
        self.printed_pdf_jobs.append(
            (printer_name, job_title, bytes(pdf_data), color, dpi, duplex)
        )

    def raw_print_bytes(
        self, printer_name: str, job_title: str, data: bytes | bytearray
    ) -> int:
        self.printed_jobs.append((printer_name, job_title, bytes(data)))
        return len(self.printed_jobs)


class TestVipAndQueueStore(unittest.TestCase):
    """Test suite for EphemeralMemoryStore VIP and queue reordering logic."""

    def setUp(self) -> None:
        self.store = EphemeralMemoryStore()

    def test_job_default_vip_and_order_index(self) -> None:
        """New jobs should default to is_vip=False and incrementing order_index."""
        job1 = self.store.add_job("doc1.pdf", b"%PDF-1.4 Data 1")
        job2 = self.store.add_job("doc2.pdf", b"%PDF-1.4 Data 2")

        self.assertFalse(job1.is_vip)
        self.assertFalse(job2.is_vip)
        self.assertLess(job1.order_index, job2.order_index)

    def test_set_job_vip_promotes_to_front(self) -> None:
        """Marking a job as VIP must prioritize it to the front of list_jobs()."""
        j1 = self.store.add_job("first.pdf", b"%PDF-1")
        j2 = self.store.add_job("second.pdf", b"%PDF-2")
        j3 = self.store.add_job("third.pdf", b"%PDF-3")

        # Initial queue: [j1, j2, j3]
        initial = [j.job_id for j in self.store.list_jobs()]
        self.assertEqual(initial, [j1.job_id, j2.job_id, j3.job_id])

        # Promote j3 to VIP
        success = self.store.set_job_vip(j3.job_id, is_vip=True)
        self.assertTrue(success)

        # j3 must now be at index 0 because it's VIP
        ordered = self.store.list_jobs()
        self.assertEqual(ordered[0].job_id, j3.job_id)
        self.assertTrue(ordered[0].is_vip)
        self.assertEqual(ordered[1].job_id, j1.job_id)
        self.assertEqual(ordered[2].job_id, j2.job_id)

    def test_multiple_vips_ordered_among_themselves(self) -> None:
        """Multiple VIP jobs are sorted among themselves, before normal jobs."""
        self.store.add_job("doc1.pdf", b"%PDF-1")
        j2 = self.store.add_job("doc2.pdf", b"%PDF-2")
        self.store.add_job("doc3.pdf", b"%PDF-3")
        j4 = self.store.add_job("doc4.pdf", b"%PDF-4")

        # Promote j4 and j2 to VIP
        self.store.set_job_vip(j4.job_id, True)
        self.store.set_job_vip(j2.job_id, True)

        ordered = self.store.list_jobs()
        # First 2 must be VIPs
        self.assertTrue(ordered[0].is_vip)
        self.assertTrue(ordered[1].is_vip)
        # Last 2 must be Normal
        self.assertFalse(ordered[2].is_vip)
        self.assertFalse(ordered[3].is_vip)

    def test_demote_vip_job(self) -> None:
        """Demoting a VIP job returns it to the regular queue section."""
        self.store.add_job("doc1.pdf", b"%PDF-1")
        j2 = self.store.add_job("doc2.pdf", b"%PDF-2")

        self.store.set_job_vip(j2.job_id, True)
        self.assertEqual(self.store.list_jobs()[0].job_id, j2.job_id)

        # Demote j2
        self.store.set_job_vip(j2.job_id, False)
        ordered = self.store.list_jobs()
        self.assertFalse(ordered[0].is_vip)
        self.assertFalse(ordered[1].is_vip)

    def test_set_job_vip_non_existent(self) -> None:
        """set_job_vip returns False for non-existent job ID."""
        self.assertFalse(self.store.set_job_vip("non-existent-id", True))

    def test_reorder_jobs(self) -> None:
        """reorder_jobs updates order according to the specified list of job IDs."""
        j1 = self.store.add_job("a.pdf", b"%PDF-a")
        j2 = self.store.add_job("b.pdf", b"%PDF-b")
        j3 = self.store.add_job("c.pdf", b"%PDF-c")

        # Reorder to [j3, j1, j2]
        success = self.store.reorder_jobs([j3.job_id, j1.job_id, j2.job_id])
        self.assertTrue(success)

        current = [j.job_id for j in self.store.list_jobs()]
        self.assertEqual(current, [j3.job_id, j1.job_id, j2.job_id])

    def test_reorder_jobs_invalid_ids(self) -> None:
        """reorder_jobs returns False if none of the IDs exist."""
        self.assertFalse(self.store.reorder_jobs(["invalid-1", "invalid-2"]))

    def test_move_job_up_and_down(self) -> None:
        """move_job shifts position up or down within priority group."""
        j1 = self.store.add_job("1.pdf", b"%PDF-1")
        j2 = self.store.add_job("2.pdf", b"%PDF-2")
        j3 = self.store.add_job("3.pdf", b"%PDF-3")

        # Move j2 UP -> should become [j2, j1, j3]
        self.assertTrue(self.store.move_job(j2.job_id, "up"))
        self.assertEqual(
            [j.job_id for j in self.store.list_jobs()],
            [j2.job_id, j1.job_id, j3.job_id],
        )

        # Move j2 DOWN -> returns to [j1, j2, j3]
        self.assertTrue(self.store.move_job(j2.job_id, "down"))
        self.assertEqual(
            [j.job_id for j in self.store.list_jobs()],
            [j1.job_id, j2.job_id, j3.job_id],
        )

        # Move j1 UP when already at top returns False
        self.assertFalse(self.store.move_job(j1.job_id, "up"))

        # Move j3 DOWN when already at bottom returns False
        self.assertFalse(self.store.move_job(j3.job_id, "down"))

        # Invalid direction or non-existent job returns False
        self.assertFalse(self.store.move_job(j1.job_id, "sideways"))
        self.assertFalse(self.store.move_job("invalid-id", "up"))

    def test_reorder_empty_or_all_fake_ids(self) -> None:
        """reorder_jobs on empty list or all fake IDs behaves safely."""
        self.assertTrue(self.store.reorder_jobs([]))
        self.assertFalse(self.store.reorder_jobs(["fake-id-1", "fake-id-2"]))

    def test_move_job_on_empty_store(self) -> None:
        """move_job on an empty store returns False without errors."""
        empty_store = EphemeralMemoryStore()
        self.assertFalse(empty_store.move_job("some-id", "up"))
        self.assertFalse(empty_store.move_job("some-id", "down"))

    def test_vip_priority_unconditional_preservation_under_reorder(self) -> None:
        """Reordering non-VIP jobs ahead of VIP jobs must NEVER override VIP precedence in list_jobs()."""
        n1 = self.store.add_job("norm1.pdf", b"%PDF-N1")
        n2 = self.store.add_job("norm2.pdf", b"%PDF-N2")
        v1 = self.store.add_job("vip1.pdf", b"%PDF-V1", is_vip=True)
        v2 = self.store.add_job("vip2.pdf", b"%PDF-V2", is_vip=True)

        # Attempt to force normal jobs to the very front: [N2, N1, V2, V1]
        success = self.store.reorder_jobs([n2.job_id, n1.job_id, v2.job_id, v1.job_id])
        self.assertTrue(success)

        # list_jobs() must still present VIP jobs first unconditionally!
        ordered = self.store.list_jobs()
        self.assertEqual(len(ordered), 4)

        # First two must be VIPs
        self.assertTrue(ordered[0].is_vip)
        self.assertTrue(ordered[1].is_vip)
        # Their internal order should reflect the reorder (v2 before v1)
        self.assertEqual(ordered[0].job_id, v2.job_id)
        self.assertEqual(ordered[1].job_id, v1.job_id)

        # Last two must be normal jobs, ordered according to reorder (n2 before n1)
        self.assertFalse(ordered[2].is_vip)
        self.assertFalse(ordered[3].is_vip)
        self.assertEqual(ordered[2].job_id, n2.job_id)
        self.assertEqual(ordered[3].job_id, n1.job_id)

    def test_concurrent_50_threads_vip_and_reorder_race_conditions(self) -> None:
        """50 concurrent threads toggling VIP and reordering must not cause race conditions or corrupt ordering."""
        import concurrent.futures
        import random

        jobs = [self.store.add_job(f"doc_{i}.pdf", b"data") for i in range(10)]
        job_ids = [j.job_id for j in jobs]

        def worker(thread_idx: int) -> None:
            rnd = random.Random(thread_idx)
            for _ in range(20):
                action = rnd.choice(
                    ["vip_on", "vip_off", "move_up", "move_down", "reorder", "list"]
                )
                target_id = rnd.choice(job_ids)

                if action == "vip_on":
                    self.store.set_job_vip(target_id, True)
                elif action == "vip_off":
                    self.store.set_job_vip(target_id, False)
                elif action == "move_up":
                    self.store.move_job(target_id, "up")
                elif action == "move_down":
                    self.store.move_job(target_id, "down")
                elif action == "reorder":
                    shuffled = list(job_ids)
                    rnd.shuffle(shuffled)
                    self.store.reorder_jobs(shuffled)
                elif action == "list":
                    snapshot = self.store.list_jobs()
                    # Verify VIP invariant: all VIP jobs appear before non-VIP jobs
                    seen_non_vip = False
                    for job in snapshot:
                        if not job.is_vip:
                            seen_non_vip = True
                        elif seen_non_vip and job.is_vip:
                            raise AssertionError(
                                f"VIP job {job.job_id} appeared after non-VIP job!"
                            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as executor:
            futures = [executor.submit(worker, i) for i in range(50)]
            for f in futures:
                f.result()

        # Final verification of queue consistency
        final_list = self.store.list_jobs()
        self.assertEqual(len(final_list), 10)
        seen_non_vip = False
        for job in final_list:
            if not job.is_vip:
                seen_non_vip = True
            elif seen_non_vip and job.is_vip:
                self.fail("In final queue, VIP job appeared after non-VIP job")


class TestKioskEndpointsIntegration(unittest.TestCase):
    """Integration test suite for supplies & queue REST endpoints and WebSockets."""

    def setUp(self) -> None:
        reset_state()
        self.state = get_state()
        self.spooler = MockSpooler()
        self.state.spooler = self.spooler
        self.app = create_app()
        self.client = TestClient(self.app)

    def test_get_kiosk_supplies_endpoint(self) -> None:
        """GET /api/kiosk/supplies returns paper, toner levels, and hardware alerts."""
        res = self.client.get("/api/kiosk/supplies")
        self.assertEqual(res.status_code, 200)
        data = res.json()

        self.assertIn("paper", data)
        self.assertIn("toner_mono", data)
        self.assertIn("toner_color", data)
        self.assertIn("hardware_alerts", data)
        self.assertEqual(data["paper"]["remaining"], 500)
        self.assertEqual(data["paper"]["status"], "ok")

    def test_post_kiosk_supplies_reset_endpoint(self) -> None:
        """POST /api/kiosk/supplies/reset reloads paper or toner."""
        # Deplete supplies
        self.state.supplies.record_print(450, 450)
        self.assertEqual(self.state.supplies.paper_remaining, 0)

        # Reset paper only
        res_paper = self.client.post(
            "/api/kiosk/supplies/reset", json={"item": "paper", "capacity": 500}
        )
        self.assertEqual(res_paper.status_code, 200)
        self.assertEqual(self.state.supplies.paper_remaining, 500)
        self.assertLess(self.state.supplies.toner_mono_remaining, 2500)

        # Reset all
        res_all = self.client.post("/api/kiosk/supplies/reset", json={"item": "all"})
        self.assertEqual(res_all.status_code, 200)
        self.assertEqual(self.state.supplies.toner_mono_remaining, 2500)
        self.assertEqual(self.state.supplies.toner_color_remaining, 1500)

        # Invalid item returns 400
        res_bad = self.client.post(
            "/api/kiosk/supplies/reset", json={"item": "invalid_item"}
        )
        self.assertEqual(res_bad.status_code, 400)

        # Negative capacity returns 400 or 422
        res_neg = self.client.post(
            "/api/kiosk/supplies/reset", json={"item": "paper", "capacity": -50}
        )
        self.assertIn(res_neg.status_code, (400, 422))

        # Zero capacity returns 400 or 422
        res_zero = self.client.post(
            "/api/kiosk/supplies/reset", json={"item": "paper", "capacity": 0}
        )
        self.assertIn(res_zero.status_code, (400, 422))

        # Malformed JSON payload returns 400 or 422
        res_malformed = self.client.post(
            "/api/kiosk/supplies/reset",
            content=b"not-a-valid-json",
            headers={"Content-Type": "application/json"},
        )
        self.assertIn(res_malformed.status_code, (400, 422))

    def test_post_kiosk_job_vip_endpoint(self) -> None:
        """POST /api/kiosk/jobs/{job_id}/vip toggles VIP status and broadcasts websocket."""
        job = self.state.store.add_job("test.pdf", b"%PDF-1.4 Sample")
        ws_mock = AsyncMock()
        self.state.ws_manager.broadcast_json = ws_mock

        # Set VIP True
        res = self.client.post(
            f"/api/kiosk/jobs/{job.job_id}/vip", json={"is_vip": True}
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["is_vip"])
        self.assertTrue(self.state.store.get_job(job.job_id).is_vip)

        # Verify WebSocket broadcast
        ws_mock.assert_called_once()
        event_data = ws_mock.call_args[0][0]
        self.assertEqual(event_data["event"], "job_reordered")
        self.assertEqual(event_data["job_id"], job.job_id)
        self.assertTrue(event_data["is_vip"])

        # Non-existent job returns 404
        res_404 = self.client.post(
            "/api/kiosk/jobs/non-existent/vip", json={"is_vip": True}
        )
        self.assertEqual(res_404.status_code, 404)

    def test_post_kiosk_job_move_endpoint(self) -> None:
        """POST /api/kiosk/jobs/{job_id}/move shifts queue position."""
        self.state.store.add_job("j1.pdf", b"%PDF-1")
        j2 = self.state.store.add_job("j2.pdf", b"%PDF-2")

        ws_mock = AsyncMock()
        self.state.ws_manager.broadcast_json = ws_mock

        # Move j2 UP
        res = self.client.post(
            f"/api/kiosk/jobs/{j2.job_id}/move", json={"direction": "up"}
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["moved"])
        self.assertEqual(self.state.store.list_jobs()[0].job_id, j2.job_id)

        # Verify WebSocket broadcast
        ws_mock.assert_called_once()
        self.assertEqual(ws_mock.call_args[0][0]["event"], "job_reordered")

        # Invalid direction returns 400
        res_bad = self.client.post(
            f"/api/kiosk/jobs/{j2.job_id}/move", json={"direction": "sideways"}
        )
        self.assertEqual(res_bad.status_code, 400)
        res_left = self.client.post(
            f"/api/kiosk/jobs/{j2.job_id}/move", json={"direction": "left"}
        )
        self.assertEqual(res_left.status_code, 400)

        # Non-existent job returns 404
        res_404 = self.client.post(
            "/api/kiosk/jobs/non-existent/move", json={"direction": "up"}
        )
        self.assertEqual(res_404.status_code, 404)

    def test_post_kiosk_jobs_reorder_endpoint(self) -> None:
        """POST /api/kiosk/jobs/reorder applies custom sequence and broadcasts."""
        j1 = self.state.store.add_job("j1.pdf", b"%PDF-1")
        j2 = self.state.store.add_job("j2.pdf", b"%PDF-2")
        j3 = self.state.store.add_job("j3.pdf", b"%PDF-3")

        ws_mock = AsyncMock()
        self.state.ws_manager.broadcast_json = ws_mock

        res = self.client.post(
            "/api/kiosk/jobs/reorder",
            json={"job_ids": [j3.job_id, j1.job_id, j2.job_id]},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.state.store.list_jobs()[0].job_id, j3.job_id)

        # Verify WebSocket broadcast
        ws_mock.assert_called_once()
        self.assertEqual(ws_mock.call_args[0][0]["event"], "job_reordered")

        # Empty job_ids returns 400
        res_empty = self.client.post("/api/kiosk/jobs/reorder", json={"job_ids": []})
        self.assertEqual(res_empty.status_code, 400)

        # Non-existent IDs return 404
        res_404 = self.client.post(
            "/api/kiosk/jobs/reorder", json={"job_ids": ["none-1", "none-2"]}
        )
        self.assertEqual(res_404.status_code, 404)

    def test_get_jobs_includes_vip_and_order_index(self) -> None:
        """GET /api/jobs includes is_vip and order_index fields for each job."""
        j1 = self.state.store.add_job("j1.pdf", b"%PDF-1")
        j2 = self.state.store.add_job("j2.pdf", b"%PDF-2")
        self.state.store.set_job_vip(j2.job_id, True)

        res = self.client.get("/api/jobs")
        self.assertEqual(res.status_code, 200)
        jobs_data = res.json()
        self.assertEqual(len(jobs_data), 2)

        # First job must be j2 (VIP)
        self.assertEqual(jobs_data[0]["job_id"], j2.job_id)
        self.assertTrue(jobs_data[0]["is_vip"])
        self.assertIn("order_index", jobs_data[0])

        # Second job must be j1 (non-VIP)
        self.assertEqual(jobs_data[1]["job_id"], j1.job_id)
        self.assertFalse(jobs_data[1]["is_vip"])
        self.assertIn("order_index", jobs_data[1])

    def test_print_job_records_supplies_deduction(self) -> None:
        """Printing a job via /api/jobs/{job_id}/print deducts paper and toner in SuppliesTracker."""
        minimal_pdf = (
            b"%PDF-1.4\n"
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
            b"xref\n0 4\n0000000000 65535 f \n"
            b"trailer\n<< /Root 1 0 R /Size 4 >>\nstartxref\n100\n%%EOF"
        )
        job = self.state.store.add_job(
            "doc.pdf",
            minimal_pdf,
            copies=2,
            color=False,
            bw_pages=1,
            color_pages=0,
        )
        job.pages = 1

        self.assertEqual(self.state.supplies.paper_remaining, 500)
        self.assertEqual(self.state.supplies.toner_mono_remaining, 2500)

        res = self.client.post(f"/api/jobs/{job.job_id}/print")
        self.assertEqual(res.status_code, 200)

        # 1 page * 2 copies = 2 sheets
        self.assertEqual(self.state.supplies.paper_remaining, 498)
        self.assertEqual(self.state.supplies.toner_mono_remaining, 2498)

    def test_frontend_kiosk_supplies_and_vip_elements(self) -> None:
        """Verify GET /client/kiosk/index.html contains Step 7 Supplies and Step 8 VIP & Drag-and-Drop interfaces."""
        res = self.client.get("/client/kiosk/index.html")
        self.assertEqual(res.status_code, 200)
        html = res.text
        res_js = self.client.get("/client/kiosk/js/app.js")
        bundle = html + ("\n" + res_js.text if res_js.status_code == 200 else "")

        # Step 7: Supplies & Telemetry
        self.assertIn('id="btnSuppliesModal"', html)
        self.assertIn('id="suppliesModal"', html)
        self.assertIn('id="hdrSupplyPaper"', html)
        self.assertIn('id="hdrSupplyMono"', html)
        self.assertIn('id="hdrSupplyColor"', html)
        self.assertIn('id="hdrSupplyAlarm"', html)
        self.assertIn('id="btnRefillPaper"', html)
        self.assertIn('id="btnRefillMono"', html)
        self.assertIn('id="btnRefillColor"', html)
        self.assertIn('id="btnRefillAll"', html)
        self.assertIn("fetchSupplies()", bundle)
        self.assertIn("/api/kiosk/supplies", bundle)
        self.assertIn("/api/kiosk/supplies/reset", bundle)

        # Step 8: VIP & Drag-and-Drop Queue
        self.assertIn('row.setAttribute("draggable", "true");', bundle)
        self.assertIn("drag-handle", bundle)
        self.assertIn("btn-move-up", bundle)
        self.assertIn("btn-move-down", bundle)
        self.assertIn("btn-vip", bundle)
        self.assertIn("vip-badge", bundle)
        self.assertIn("/api/kiosk/jobs/reorder", bundle)
        self.assertIn("/vip", bundle)
        self.assertIn("/move", bundle)
        self.assertIn("job_reordered", bundle)


if __name__ == "__main__":
    unittest.main()
