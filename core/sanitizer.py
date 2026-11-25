"""
ZeroPrint Core File Sanitizer.

Enforces zero-trace security boundaries by verifying file contents
via magic bytes inspection and archive parsing, completely ignoring
untrusted user file extensions.
"""

from __future__ import annotations

import io
import os
import zipfile
from typing import Final


class SecurityViolationError(Exception):
    """Raised when an uploaded file violates security rules or contains dangerous signatures."""


class FileSanitizer:
    """Validates uploaded payloads strictly using magic bytes and structural checks."""

    # Immediate rejection signatures
    DANGEROUS_SIGNATURES: Final[list[tuple[bytes, str]]] = [
        (b"MZ", "Windows PE executable (MZ header)"),
        (b"\x7fELF", "Linux ELF binary"),
        (b"#!", "Executable script shebang"),
    ]

    # Office macro project indicators
    MACRO_FILE_NAMES: Final[set[str]] = {
        "vbaproject.bin",
        "vbadproject.bin",
    }

    ALLOWED_IMAGE_EXTENSIONS: Final[tuple[str, ...]] = (".png", ".jpg", ".jpeg")

    @classmethod
    def validate_image_magic_bytes(cls, data: bytes | bytearray, filename: str) -> str:
        """
        Inspect raw image data magic bytes and reject non-image or dangerous payloads.

        Args:
            data: Raw uploaded file bytes.
            filename: Original filename provided by client.

        Returns:
            Normalized image format ('png' or 'jpeg').

        Raises:
            SecurityViolationError: If payload is empty, dangerous, or not a valid PNG/JPG image.
        """
        if not data or len(data) == 0:
            raise SecurityViolationError("File is empty (0 bytes).")

        raw_bytes = bytes(data) if isinstance(data, (bytearray, memoryview)) else data

        for sig, description in cls.DANGEROUS_SIGNATURES:
            if raw_bytes.startswith(sig):
                raise SecurityViolationError(
                    f"Security violation: {description} detected in '{filename}'"
                )

        basename = os.path.basename((filename or "").replace("\\", "/").strip()).lower()
        _, ext = os.path.splitext(basename)

        if ext and ext not in cls.ALLOWED_IMAGE_EXTENSIONS:
            raise SecurityViolationError(
                f"Unsupported image extension '{ext}' in '{filename}'"
            )

        is_png = raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        is_jpg = raw_bytes.startswith(b"\xff\xd8\xff")

        if is_png and (not ext or ext == ".png"):
            return "png"
        if is_jpg and (not ext or ext in (".jpg", ".jpeg")):
            return "jpeg"

        prefix = raw_bytes[:8]
        raise SecurityViolationError(
            f"Unsupported image format or mismatched magic bytes ({prefix!r}) for: '{filename}'"
        )

    @classmethod
    def validate_magic_bytes(cls, data: bytes | bytearray, filename: str) -> str:
        """
        Inspect raw file data magic bytes and archive structure.

        Args:
            data: Raw file payload bytes.
            filename: Original filename provided by client.

        Returns:
            The normalized detected file type ('pdf', 'docx', 'pptx').

        Raises:
            SecurityViolationError: If file is empty, dangerous, mismatched, or unsupported.
        """
        if not data or len(data) == 0:
            raise SecurityViolationError("File is empty (0 bytes).")

        raw_bytes = bytes(data) if isinstance(data, (bytearray, memoryview)) else data

        # 1. Immediate rejection of known dangerous executable/script signatures
        for sig, description in cls.DANGEROUS_SIGNATURES:
            if raw_bytes.startswith(sig):
                raise SecurityViolationError(
                    f"Security violation: {description} detected in '{filename}'"
                )

        lower_fn = filename.lower().strip() if filename else ""

        # 2. Check for PDF (%PDF-)
        if raw_bytes.startswith(b"%PDF-"):
            # Reject if masked with executable extension
            if lower_fn.endswith(
                (".exe", ".dll", ".so", ".bin", ".bat", ".cmd", ".vbs", ".ps1", ".sh")
            ):
                raise SecurityViolationError(
                    f"Executable file extension disguised as PDF: '{filename}'"
                )
            return "pdf"

        # 3. Check for ZIP container (PK\x03\x04) -> DOCX or PPTX
        if raw_bytes.startswith(b"PK\x03\x04"):
            if not lower_fn.endswith((".docx", ".pptx")):
                raise SecurityViolationError(
                    f"ZIP container only permitted for .docx and .pptx files, received: '{filename}'"
                )

            # In-memory inspection of the ZIP archive without writing to disk
            try:
                with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                    namelist = zf.namelist()
                    normalized_members: set[str] = set()

                    # Inspect every member inside the ZIP
                    for member_name in namelist:
                        normalized = member_name.lower().replace("\\", "/").lstrip("/")
                        normalized_members.add(normalized)
                        basename = os.path.basename(normalized)

                        # Check for VBA macro projects or macro scripts
                        if (
                            basename in cls.MACRO_FILE_NAMES
                            or "vbaproject.bin" in normalized
                            or normalized.endswith(".vba")
                            or "vba" in normalized.split("/")
                        ):
                            raise SecurityViolationError(
                                f"Dangerous macro/VBA project detected in container: '{member_name}'"
                            )

                        # Reject any embedded executables or binaries
                        if normalized.endswith(
                            (".exe", ".dll", ".bat", ".cmd", ".vbs", ".ps1", ".sh")
                        ):
                            raise SecurityViolationError(
                                f"Dangerous embedded executable detected in archive: '{member_name}'"
                            )

                    if lower_fn.endswith(".docx"):
                        if "word/document.xml" not in normalized_members:
                            raise SecurityViolationError(
                                "Invalid DOCX container: missing required 'word/document.xml'"
                            )
                        return "docx"
                    elif lower_fn.endswith(".pptx"):
                        if "ppt/presentation.xml" not in normalized_members:
                            raise SecurityViolationError(
                                "Invalid PPTX container: missing required 'ppt/presentation.xml'"
                            )
                        return "pptx"
            except zipfile.BadZipFile as e:
                raise SecurityViolationError(
                    f"Corrupted or invalid ZIP archive structure: {e}"
                ) from e

        # 4. Reject any other file signature or unknown format
        prefix = raw_bytes[:8]
        raise SecurityViolationError(
            f"Unsupported file format or invalid magic bytes ({prefix!r}) for: '{filename}'"
        )


# Convenience module-level function alias
validate_magic_bytes = FileSanitizer.validate_magic_bytes
validate_image_magic_bytes = FileSanitizer.validate_image_magic_bytes
