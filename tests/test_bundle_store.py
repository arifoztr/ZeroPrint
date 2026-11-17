"""Unit tests for Multi-File Bundle (Single Queue Tag) support in EphemeralMemoryStore."""

from __future__ import annotations

import time
import unittest

from core.memory_store import EphemeralMemoryStore


class TestBundleMemoryStore(unittest.TestCase):
    """Test suite for multi-file bundle grouping and single-tag sharing."""

    def setUp(self) -> None:
        self.store = EphemeralMemoryStore()

    def test_single_tag_shared_across_bundle(self) -> None:
        """All files added with the same bundle_id must share the exact same #tag."""
        j1 = self.store.add_job("cover.pdf", b"%PDF-cover", bundle_id="b-100")
        j2 = self.store.add_job("chapter1.pdf", b"%PDF-ch1", bundle_id="b-100")
        j3 = self.store.add_job("appendix.pdf", b"%PDF-app", bundle_id="b-100")

        self.assertEqual(j1.tag, "#01")
        self.assertEqual(j2.tag, "#01")
        self.assertEqual(j3.tag, "#01")
        self.assertEqual(j1.bundle_id, "b-100")
        self.assertEqual(j2.bundle_id, "b-100")
        self.assertEqual(j3.bundle_id, "b-100")

        bundle_jobs = self.store.get_bundle_jobs("b-100")
        self.assertEqual(
            [j.job_id for j in bundle_jobs], [j1.job_id, j2.job_id, j3.job_id]
        )

        tag_jobs = self.store.get_jobs_by_tag(" #01 ")
        self.assertEqual(
            [j.job_id for j in tag_jobs], [j1.job_id, j2.job_id, j3.job_id]
        )

    def test_different_bundles_and_standalone_get_distinct_tags(self) -> None:
        """Different bundle_ids and standalone jobs must receive distinct tags."""
        a1 = self.store.add_job("a1.pdf", b"%PDF-a1", bundle_id="bundle-a")
        a2 = self.store.add_job("a2.pdf", b"%PDF-a2", bundle_id="bundle-a")
        s1 = self.store.add_job("standalone.pdf", b"%PDF-s1")
        b1 = self.store.add_job("b1.pdf", b"%PDF-b1", bundle_id="bundle-b")

        self.assertEqual(a1.tag, "#01")
        self.assertEqual(a2.tag, "#01")
        self.assertEqual(s1.tag, "#02")
        self.assertEqual(b1.tag, "#03")
        self.assertIsNone(s1.bundle_id)

    def test_bundle_capacity_counts_tags_not_files(self) -> None:
        """Multiple files in one bundle only consume a single tag slot."""
        small_store = EphemeralMemoryStore(max_capacity=2)
        small_store.add_job("f1.pdf", b"1", bundle_id="b1")
        small_store.add_job("f2.pdf", b"2", bundle_id="b1")
        small_store.add_job("f3.pdf", b"3", bundle_id="b1")
        small_store.add_job("g1.pdf", b"4", bundle_id="b2")
        small_store.add_job("g2.pdf", b"5", bundle_id="b2")

        self.assertEqual(len(small_store), 5)
        with self.assertRaises(RuntimeError):
            small_store.add_job("h1.pdf", b"6", bundle_id="b3")

    def test_shred_bundle_zeroizes_and_frees_tag_for_reallocation(self) -> None:
        """shred_bundle must 0x00-wipe all payloads in the bundle and recycle its tag."""
        small_store = EphemeralMemoryStore(max_capacity=2)
        b1_a = small_store.add_job("a.pdf", b"SECRET_A", bundle_id="b1")
        b1_b = small_store.add_job("b.pdf", b"SECRET_B", bundle_id="b1")
        b2_a = small_store.add_job("c.pdf", b"SECRET_C", bundle_id="b2")

        self.assertEqual(b1_a.tag, "#01")
        self.assertEqual(b2_a.tag, "#02")

        shredded_count = small_store.shred_bundle("b1")
        self.assertEqual(shredded_count, 2)
        self.assertTrue(b1_a.is_shredded)
        self.assertTrue(b1_b.is_shredded)
        self.assertTrue(all(b == 0 for b in b1_a._ciphertext))
        self.assertTrue(all(b == 0 for b in b1_b._ciphertext))
        self.assertEqual(b1_a.size, len(b"SECRET_A"))
        self.assertEqual(b1_b.size, len(b"SECRET_B"))
        with self.assertRaises(ValueError):
            b1_a.decrypt_payload()
        self.assertFalse(b2_a.is_shredded)
        self.assertEqual(b2_a.decrypt_payload(), bytearray(b"SECRET_C"))
        self.assertEqual(small_store.get_bundle_jobs("b1"), [])
        self.assertEqual(len(small_store), 1)

        # Tag #01 is now free and must be re-allocated
        b3_a = small_store.add_job("d.pdf", b"DATA_D", bundle_id="b3")
        self.assertEqual(b3_a.tag, "#01")

        # Shredding non-existent bundle returns 0
        self.assertEqual(small_store.shred_bundle("does-not-exist"), 0)

    def test_bundle_vip_inheritance_and_set_bundle_vip(self) -> None:
        """Bundles inherit VIP status on add_job and update uniformly via set_bundle_vip."""
        # Existing VIP bundle -> new file inherits is_vip=True
        v1 = self.store.add_job("v1.pdf", b"1", is_vip=True, bundle_id="vip-bundle")
        v2 = self.store.add_job("v2.pdf", b"2", is_vip=False, bundle_id="vip-bundle")
        self.assertTrue(v1.is_vip)
        self.assertTrue(v2.is_vip)

        # Normal standalone job and normal bundle
        s1 = self.store.add_job("s1.pdf", b"3")
        n1 = self.store.add_job("n1.pdf", b"4", bundle_id="norm-bundle")
        n2 = self.store.add_job("n2.pdf", b"5", bundle_id="norm-bundle")

        # Promote norm-bundle to VIP
        updated = self.store.set_bundle_vip("norm-bundle", True)
        self.assertEqual(len(updated), 2)
        self.assertTrue(all(j.is_vip for j in updated))

        # VIP jobs (vip-bundle + norm-bundle) must appear before standalone s1
        ordered_ids = [j.job_id for j in self.store.list_jobs()]
        self.assertEqual(
            ordered_ids,
            [v1.job_id, v2.job_id, n1.job_id, n2.job_id, s1.job_id],
        )

        # Demote norm-bundle back to normal
        demoted = self.store.set_bundle_vip("norm-bundle", False)
        self.assertTrue(all(not j.is_vip for j in demoted))
        ordered_after_demote = [j.job_id for j in self.store.list_jobs()]
        self.assertEqual(
            ordered_after_demote,
            [v1.job_id, v2.job_id, s1.job_id, n1.job_id, n2.job_id],
        )

        # Non-existent bundle returns empty list
        self.assertEqual(self.store.set_bundle_vip("missing", True), [])

    def test_list_bundles_grouping_and_order(self) -> None:
        """list_bundles groups bundled jobs and preserves VIP-first queue order."""
        now = time.time()
        n1 = self.store.add_job("n1.pdf", b"1", created_at=now + 1, bundle_id="b-norm")
        s1 = self.store.add_job("s1.pdf", b"2", created_at=now + 2)
        n2 = self.store.add_job("n2.pdf", b"3", created_at=now + 3, bundle_id="b-norm")
        v1 = self.store.add_job(
            "v1.pdf", b"4", created_at=now + 4, is_vip=True, bundle_id="b-vip"
        )
        v2 = self.store.add_job("v2.pdf", b"5", created_at=now + 5, bundle_id="b-vip")

        groups = self.store.list_bundles()
        self.assertEqual(len(groups), 3)

        # Group 0: VIP bundle
        self.assertEqual(groups[0]["bundle_id"], "b-vip")
        self.assertEqual(groups[0]["tag"], v1.tag)
        self.assertTrue(groups[0]["is_vip"])
        self.assertEqual(groups[0]["count"], 2)
        self.assertEqual([j.job_id for j in groups[0]["jobs"]], [v1.job_id, v2.job_id])

        # Group 1: Normal bundle
        self.assertEqual(groups[1]["bundle_id"], "b-norm")
        self.assertEqual(groups[1]["tag"], n1.tag)
        self.assertFalse(groups[1]["is_vip"])
        self.assertEqual(groups[1]["count"], 2)
        self.assertEqual([j.job_id for j in groups[1]["jobs"]], [n1.job_id, n2.job_id])

        # Group 2: Standalone job
        self.assertIsNone(groups[2]["bundle_id"])
        self.assertEqual(groups[2]["tag"], s1.tag)
        self.assertFalse(groups[2]["is_vip"])
        self.assertEqual(groups[2]["count"], 1)
        self.assertEqual([j.job_id for j in groups[2]["jobs"]], [s1.job_id])

    def test_cleanup_expired_and_shred_all_with_bundles(self) -> None:
        """cleanup_expired and shred_all individually 0x00-wipe bundled jobs."""
        now = time.time()
        old_1 = self.store.add_job(
            "old1.pdf", b"OLD_SECRET_1", created_at=now - 300, bundle_id="b-mixed"
        )
        old_2 = self.store.add_job(
            "old2.pdf", b"OLD_SECRET_2", created_at=now - 250, bundle_id="b-mixed"
        )
        fresh = self.store.add_job(
            "fresh.pdf", b"FRESH_SECRET", created_at=now - 10, bundle_id="b-mixed"
        )

        expired_count = self.store.cleanup_expired(ttl_seconds=180.0)
        self.assertEqual(expired_count, 2)
        self.assertTrue(old_1.is_shredded)
        self.assertTrue(old_2.is_shredded)
        self.assertFalse(fresh.is_shredded)
        self.assertEqual(len(self.store.get_bundle_jobs("b-mixed")), 1)

        # shred_all wipes remaining jobs
        other = self.store.add_job("other.pdf", b"OTHER_SECRET", bundle_id="b-other")
        wiped = self.store.shred_all()
        self.assertEqual(wiped, 2)
        self.assertTrue(fresh.is_shredded)
        self.assertTrue(other.is_shredded)
        self.assertEqual(len(self.store), 0)


if __name__ == "__main__":
    unittest.main()
