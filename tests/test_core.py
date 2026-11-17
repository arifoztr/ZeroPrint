"""
Unit tests for ZeroPrint Core package.

Covers:
- FileSanitizer magic bytes inspection & security rules:
  - Valid PDF magic bytes acceptance
  - Disguised .exe (MZ header renamed to document.pdf) rejection
  - Linux ELF and shebang script rejection
  - Valid in-memory .docx / .pptx acceptance
  - Macro-infected .docx (vbaProject.bin) rejection
  - Mismatched or corrupted container rejection
- EphemeralMemoryStore:
  - Adding and retrieving print jobs
  - Sequential #Tag allocation (#01, #02, etc.)
  - In-place buffer zeroization (G-S5 compliance) via shred_job
  - TTL expiration and auto-cleanup of expired jobs
  - Store clearing and thread-safety
"""

from __future__ import annotations

import io
import time
import unittest
import zipfile

from core.memory_store import EphemeralMemoryStore, PrintJob
from core.sanitizer import FileSanitizer, SecurityViolationError, validate_magic_bytes


def create_in_memory_docx(
    with_vba: bool = False, missing_document_xml: bool = False
) -> bytes:
    """Helper to generate a minimal in-memory DOCX archive."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        # Always write at least one member so local header PK\x03\x04 is written
        zf.writestr("[Content_Types].xml", "<?xml version='1.0'?><Types></Types>")
        if not missing_document_xml:
            zf.writestr(
                "word/document.xml",
                "<?xml version='1.0'?><w:document><w:body><w:p><w:r><w:t>ZeroPrint Test</w:t></w:r></w:p></w:body></w:document>",
            )
        if with_vba:
            # Emulate an embedded VBA project file
            zf.writestr(
                "word/vbaProject.bin",
                b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1FAKE_VBA_PAYLOAD",
            )
    return buffer.getvalue()


def create_in_memory_pptx(with_vba: bool = False) -> bytes:
    """Helper to generate a minimal in-memory PPTX archive."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "ppt/presentation.xml",
            "<?xml version='1.0'?><p:presentation></p:presentation>",
        )
        if with_vba:
            zf.writestr("ppt/vbaProject.bin", b"VBA_MACRO_BYTES")
    return buffer.getvalue()


# =========================================================================
# FileSanitizer Test Suite
# =========================================================================


class TestFileSanitizer(unittest.TestCase):
    """Tests for file validation and anti-malware magic bytes filtering."""

    def test_valid_pdf_magic_bytes_accepted(self):
        """Valid PDF magic bytes (%PDF-) must be recognized as 'pdf'."""
        pdf_data = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF"
        result = FileSanitizer.validate_magic_bytes(pdf_data, "invoice.pdf")
        self.assertEqual(result, "pdf")

        # Upper case extension check
        result_upper = validate_magic_bytes(pdf_data, "DOCUMENT.PDF")
        self.assertEqual(result_upper, "pdf")

    def test_disguised_exe_as_pdf_rejected(self):
        """A Windows PE executable (MZ header) disguised with .pdf extension must be rejected."""
        fake_pdf = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00"
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(fake_pdf, "document.pdf")
        self.assertIn("MZ header", str(ctx.exception))

    def test_disguised_elf_binary_rejected(self):
        """A Linux ELF binary with .pdf filename must raise SecurityViolationError."""
        elf_data = b"\x7fELF\x02\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(elf_data, "thesis.pdf")
        self.assertIn("ELF", str(ctx.exception))

    def test_disguised_shebang_script_rejected(self):
        """A script with shebang (#!) must raise SecurityViolationError."""
        script_data = b"#!/usr/bin/env python3\nimport os\nos.system('calc.exe')"
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(script_data, "assignment.pdf")
        self.assertIn("shebang", str(ctx.exception).lower())

    def test_empty_file_rejected(self):
        """An empty file (0 bytes) must raise SecurityViolationError immediately."""
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(b"", "empty.pdf")
        self.assertIn("empty", str(ctx.exception).lower())

    def test_valid_in_memory_docx_accepted(self):
        """A clean in-memory DOCX package must be accepted and recognized as 'docx'."""
        docx_bytes = create_in_memory_docx(with_vba=False)
        result = FileSanitizer.validate_magic_bytes(docx_bytes, "report.docx")
        self.assertEqual(result, "docx")

    def test_macro_infected_docx_rejected(self):
        """A DOCX archive containing vbaProject.bin must be rejected with SecurityViolationError."""
        infected_docx = create_in_memory_docx(with_vba=True)
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(infected_docx, "report.docx")
        self.assertIn("macro", str(ctx.exception).lower())

    def test_valid_in_memory_pptx_accepted(self):
        """A clean in-memory PPTX package must be accepted and recognized as 'pptx'."""
        pptx_bytes = create_in_memory_pptx(with_vba=False)
        result = FileSanitizer.validate_magic_bytes(pptx_bytes, "presentation.pptx")
        self.assertEqual(result, "pptx")

    def test_macro_infected_pptx_rejected(self):
        """A PPTX package containing vbaProject.bin must be rejected with SecurityViolationError."""
        infected_pptx = create_in_memory_pptx(with_vba=True)
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(infected_pptx, "presentation.pptx")
        self.assertIn("macro", str(ctx.exception).lower())

    def test_zip_with_disallowed_extension_rejected(self):
        """A standard .zip archive with PK magic bytes must be rejected if not docx/pptx."""
        docx_bytes = create_in_memory_docx(with_vba=False)
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(docx_bytes, "payload.zip")
        self.assertIn("ZIP container only permitted", str(ctx.exception))

    def test_docx_missing_required_structure_rejected(self):
        """A DOCX missing 'word/document.xml' must be rejected as an invalid container."""
        broken_docx = create_in_memory_docx(with_vba=False, missing_document_xml=True)
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(broken_docx, "corrupt.docx")
        self.assertIn("missing required 'word/document.xml'", str(ctx.exception))

    def test_corrupted_zip_archive_rejected(self):
        """A truncated or malformed ZIP payload must raise SecurityViolationError."""
        corrupt_bytes = b"PK\x03\x04\x00\x00\x00\x00TRUNCATED_GARBAGE"
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(corrupt_bytes, "broken.docx")
        self.assertIn("Corrupted or invalid ZIP", str(ctx.exception))

    def test_unsupported_file_types_rejected(self):
        """Random binary or image bytes must be rejected as unsupported formats."""
        random_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        with self.assertRaises(SecurityViolationError) as ctx:
            FileSanitizer.validate_magic_bytes(random_bytes, "photo.png")
        self.assertIn("Unsupported file format", str(ctx.exception))


# =========================================================================
# EphemeralMemoryStore Test Suite
# =========================================================================


class TestEphemeralMemoryStore(unittest.TestCase):
    """Tests for zero-trace in-memory print job store and shredding."""

    def setUp(self):
        self.store = EphemeralMemoryStore()

    def test_add_and_get_job(self):
        """Adding a job stores it in memory and makes it retrievable by ID."""
        data = b"%PDF-1.7 Test Content"
        job = self.store.add_job(
            filename="lecture_notes.pdf",
            data=data,
            copies=2,
            color=True,
            page_range="1-5",
        )

        self.assertIsInstance(job, PrintJob)
        self.assertEqual(job.filename, "lecture_notes.pdf")
        self.assertEqual(job.copies, 2)
        self.assertTrue(job.color)
        self.assertEqual(job.page_range, "1-5")
        self.assertEqual(job.tag, "#01")
        self.assertFalse(hasattr(job, "payload"))
        self.assertEqual(job.size, len(data))
        decrypted = job.decrypt_payload()
        self.assertIsInstance(decrypted, bytearray)
        self.assertEqual(decrypted, bytearray(data))
        decrypted[:] = b"\x00" * len(decrypted)

        # Retrieve from store
        retrieved = self.store.get_job(job.job_id)
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.job_id, job.job_id)

    def test_tag_allocation_sequential(self):
        """Tags must be allocated sequentially: #01, #02, #03, etc."""
        job1 = self.store.add_job("doc1.pdf", b"%PDF-1.4 Data 1")
        job2 = self.store.add_job("doc2.pdf", b"%PDF-1.4 Data 2")
        job3 = self.store.add_job("doc3.pdf", b"%PDF-1.4 Data 3")

        self.assertEqual(job1.tag, "#01")
        self.assertEqual(job2.tag, "#02")
        self.assertEqual(job3.tag, "#03")

        # Lookup by tag
        found = self.store.get_job_by_tag("#02")
        self.assertIsNotNone(found)
        self.assertEqual(found.job_id, job2.job_id)

    def test_in_place_zeroization_on_shred_job(self):
        """
        G-S5 Zeroization requirement:
        shred_job must overwrite the mutable bytearray buffer with 0x00
        in place before deleting references.
        """
        secret_payload = b"TopSecretMedicalReport1234567890"
        job = self.store.add_job("secret.pdf", secret_payload)

        # Hold direct references to the encrypted RAM envelope buffers
        ct_ref = job._ciphertext
        key_ref = job._aes_key
        nonce_ref = job._aes_nonce
        self.assertFalse(hasattr(job, "payload"))
        self.assertEqual(job.size, len(secret_payload))
        self.assertEqual(job.decrypt_payload(), bytearray(secret_payload))
        self.assertFalse(job.is_shredded)

        # Perform secure shredding
        shred_result = self.store.shred_job(job.job_id)
        self.assertTrue(shred_result)

        # 1. Job is no longer accessible via store
        self.assertIsNone(self.store.get_job(job.job_id))
        self.assertEqual(len(self.store), 0)

        # 2. Envelope buffers are zeroed out in place
        self.assertGreater(len(ct_ref), len(secret_payload))
        self.assertTrue(all(byte == 0 for byte in ct_ref))
        self.assertTrue(all(byte == 0 for byte in key_ref))
        self.assertTrue(all(byte == 0 for byte in nonce_ref))
        self.assertTrue(job.is_shredded)

        # Attempting to shred non-existent job returns False
        self.assertFalse(self.store.shred_job("non-existent-id"))

    def test_ttl_expiration_cleanup(self):
        """Jobs older than ttl_seconds must be shredded and purged."""
        now = time.time()
        # Add 2 expired jobs (created 250s and 200s ago)
        job_old_1 = self.store.add_job(
            "old1.pdf", b"Old File 1 Content", created_at=now - 250.0
        )
        job_old_2 = self.store.add_job(
            "old2.pdf", b"Old File 2 Content", created_at=now - 200.0
        )
        # Add 1 fresh job (created now)
        job_fresh = self.store.add_job(
            "fresh.pdf", b"Fresh File Content", created_at=now
        )

        ref_old_1 = job_old_1._ciphertext
        ref_old_2 = job_old_2._ciphertext
        ref_fresh = job_fresh._ciphertext

        self.assertEqual(len(self.store), 3)

        # Run cleanup with default TTL (180.0 seconds)
        shredded_count = self.store.cleanup_expired(ttl_seconds=180.0)
        self.assertEqual(shredded_count, 2)

        # Expired jobs are purged and zeroized
        self.assertIsNone(self.store.get_job(job_old_1.job_id))
        self.assertIsNone(self.store.get_job(job_old_2.job_id))
        self.assertTrue(all(b == 0 for b in ref_old_1))
        self.assertTrue(all(b == 0 for b in ref_old_2))
        self.assertTrue(job_old_1.is_shredded)
        self.assertTrue(job_old_2.is_shredded)

        # Fresh job remains untouched in memory
        self.assertIsNotNone(self.store.get_job(job_fresh.job_id))
        self.assertEqual(len(self.store), 1)
        self.assertFalse(job_fresh.is_shredded)
        self.assertGreater(len(ref_fresh), 0)
        self.assertEqual(job_fresh.decrypt_payload(), bytearray(b"Fresh File Content"))

    def test_clear_wipes_all_jobs(self):
        """Clearing the store must securely zeroize all active jobs."""
        job1 = self.store.add_job("a.pdf", b"Content A")
        job2 = self.store.add_job("b.pdf", b"Content B")
        ref1 = job1._ciphertext
        ref2 = job2._ciphertext

        count = self.store.clear()
        self.assertEqual(count, 2)
        self.assertEqual(len(self.store), 0)
        self.assertTrue(all(b == 0 for b in ref1))
        self.assertTrue(all(b == 0 for b in ref2))
        self.assertTrue(job1.is_shredded)
        self.assertTrue(job2.is_shredded)

    def test_encrypted_envelope_and_multi_buffer_shred(self):
        """add_job creates an encrypted RAM envelope and shred() zeroizes all envelope buffers in-place."""
        secret = b"%PDF-1.7\nTopSecretEnvelopePayload123456\n%%EOF"
        job = self.store.add_job("envelope.pdf", secret)

        self.assertFalse(hasattr(job, "payload"))
        self.assertEqual(job.size, len(secret))
        self.assertEqual(len(job._aes_key), 32)
        self.assertEqual(len(job._aes_nonce), 12)
        self.assertGreater(len(job._ciphertext), 0)
        self.assertNotIn(b"TopSecretEnvelopePayload123456", job._ciphertext)
        self.assertEqual(job.decrypt_payload(), bytearray(secret))

        ct_ref = job._ciphertext
        key_ref = job._aes_key
        nonce_ref = job._aes_nonce

        self.assertTrue(self.store.shred_job(job.job_id))
        self.assertEqual(job.size, len(secret))
        self.assertTrue(all(b == 0 for b in ct_ref))
        self.assertTrue(all(b == 0 for b in key_ref))
        self.assertTrue(all(b == 0 for b in nonce_ref))
        self.assertTrue(job.is_shredded)
        with self.assertRaises(ValueError):
            job.decrypt_payload()

    def test_no_plaintext_retained_in_store_after_add_job(self):
        """add_job must zeroize plaintext buffers and retain only ciphertext in the store."""
        canary = b"PLAINTEXT_CANARY_MUST_NOT_REMAIN_987654"
        secret_bytes = b"%PDF-1.7\n" + canary + b"\n%%EOF"
        secret_ba = bytearray(secret_bytes)

        job = self.store.add_job("no_plaintext.pdf", secret_ba)

        # Caller-provided mutable bytearray was zeroized by add_job()
        self.assertTrue(all(b == 0 for b in secret_ba))
        self.assertNotIn(canary, secret_ba)

        # PrintJob does not expose or store a plaintext payload attribute
        self.assertFalse(hasattr(job, "payload"))
        self.assertEqual(job.size, len(secret_bytes))
        self.assertFalse(job.is_shredded)

        # No field on the stored PrintJob contains the plaintext canary
        stored_job = self.store._jobs[job.job_id]
        for attr_val in stored_job.__dict__.values():
            if isinstance(attr_val, (bytes, bytearray)):
                self.assertNotIn(canary, bytes(attr_val))
            elif isinstance(attr_val, str):
                self.assertNotIn(canary.decode("ascii"), attr_val)

        # On-demand decryption still recovers the exact plaintext until shredded
        decrypted = job.decrypt_payload()
        try:
            self.assertEqual(decrypted, bytearray(secret_bytes))
        finally:
            decrypted[:] = b"\x00" * len(decrypted)

    def test_set_job_vip_updates_entire_bundle(self):
        """set_job_vip on a bundled job must propagate VIP status and order across siblings."""
        j1 = self.store.add_job("a.pdf", b"A", bundle_id="bundle-1")
        j2 = self.store.add_job("b.pdf", b"B", bundle_id="bundle-1")
        standalone = self.store.add_job("c.pdf", b"C")

        self.assertTrue(self.store.set_job_vip(j1.job_id, is_vip=True))
        self.assertTrue(j1.is_vip)
        self.assertTrue(j2.is_vip)
        self.assertFalse(standalone.is_vip)

        ordered = self.store.list_jobs()
        self.assertEqual(
            [j.job_id for j in ordered], [j1.job_id, j2.job_id, standalone.job_id]
        )

        self.assertTrue(self.store.set_job_vip(j2.job_id, is_vip=False))
        self.assertFalse(j1.is_vip)
        self.assertFalse(j2.is_vip)

    def test_update_job_settings_validations_and_clamping(self):
        """update_job_settings validates nup, paper_size, orientation and clamps counts >= 0."""
        job = self.store.add_job("settings.pdf", b"DATA")

        with self.assertRaises(ValueError):
            self.store.update_job_settings(job.job_id, nup=3)
        with self.assertRaises(ValueError):
            self.store.update_job_settings(job.job_id, paper_size="A5")
        with self.assertRaises(ValueError):
            self.store.update_job_settings(job.job_id, orientation="diagonal")

        updated = self.store.update_job_settings(
            job.job_id,
            nup=2,
            paper_size="a3",
            orientation="LANDSCAPE",
            color_pages=-5,
            bw_pages=-2,
            total_faces=-1,
        )
        self.assertIsNotNone(updated)
        self.assertEqual(updated.nup, 2)
        self.assertEqual(updated.paper_size, "A3")
        self.assertEqual(updated.orientation, "landscape")
        self.assertEqual(updated.color_pages, 0)
        self.assertEqual(updated.bw_pages, 0)
        self.assertEqual(updated.total_faces, 0)

    def test_reorder_jobs_partial_list_avoids_order_collision(self):
        """Partial reorder_jobs shifts unmentioned jobs to start at len(valid_ids) without collisions."""
        j1 = self.store.add_job("1.pdf", b"1")
        j2 = self.store.add_job("2.pdf", b"2")
        j3 = self.store.add_job("3.pdf", b"3")
        j4 = self.store.add_job("4.pdf", b"4")

        # Partial list with a duplicate and an unknown ID
        ok = self.store.reorder_jobs([j3.job_id, j3.job_id, "missing-id", j1.job_id])
        self.assertTrue(ok)

        self.assertEqual(j3.order_index, 0)
        self.assertEqual(j1.order_index, 1)
        self.assertEqual(j2.order_index, 2)
        self.assertEqual(j4.order_index, 3)
        self.assertEqual(
            [j.job_id for j in self.store.list_jobs()],
            [j3.job_id, j1.job_id, j2.job_id, j4.job_id],
        )


if __name__ == "__main__":
    unittest.main()
