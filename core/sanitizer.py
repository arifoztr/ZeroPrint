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

    # Additional binary/archive headers rejected when disguised as .txt
    TXT_DISGUISED_SIGNATURES: Final[list[tuple[bytes, str]]] = [
        (b"%PDF-", "PDF document disguised as .txt"),
        (b"PK\x03\x04", "ZIP archive disguised as .txt"),
        (b"PK\x05\x06", "ZIP archive disguised as .txt"),
        (b"PK\x07\x08", "ZIP archive disguised as .txt"),
        (b"\xd0\xcf\x11\xe0", "OLE2 binary container disguised as .txt"),
        (b"Rar!\x1a\x07", "RAR archive disguised as .txt"),
        (b"7z\xbc\xaf\x27\x1c", "7z archive disguised as .txt"),
        (b"\x1f\x8b\x08", "GZIP archive disguised as .txt"),
        (b"\x89PNG\r\n\x1a\n", "PNG image disguised as .txt"),
        (b"\xff\xd8\xff", "JPEG image disguised as .txt"),
    ]

    # Office macro project indicators
    MACRO_FILE_NAMES: Final[set[str]] = {
        "vbaproject.bin",
        "vbadproject.bin",
    }

    MACRO_EXCEL_EXTENSIONS: Final[tuple[str, ...]] = (
        ".xlsm",
        ".xlsb",
        ".xltm",
        ".xlam",
    )
    LEGACY_EXCEL_EXTENSIONS: Final[tuple[str, ...]] = (".xls",)

    EMBEDDED_EXECUTABLE_EXTENSIONS: Final[tuple[str, ...]] = (
        ".exe",
        ".dll",
        ".bat",
        ".cmd",
        ".ps1",
        ".vbs",
        ".js",
        ".scr",
        ".hta",
        ".sh",
    )
    DOUBLE_EXT_DANGEROUS_STEMS: Final[tuple[str, ...]] = (
        ".exe",
        ".dll",
        ".so",
        ".bin",
        ".bat",
        ".cmd",
        ".vbs",
        ".ps1",
        ".sh",
        ".scr",
        ".hta",
        ".js",
        ".msi",
        ".com",
        ".pif",
    )

    MAX_TXT_BYTES: Final[int] = 5 * 1024 * 1024
    MAX_ZIP_ENTRIES: Final[int] = 2048
    MAX_ZIP_UNCOMPRESSED_BYTES: Final[int] = 64 * 1024 * 1024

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
    def _validate_txt_payload(
        cls, raw_bytes: bytes, filename: str, basename: str
    ) -> str:
        """Validate plain text (.txt) size, filename spoofing, binary headers, and encoding."""
        stem, _ = os.path.splitext(basename)
        if stem.endswith(cls.DOUBLE_EXT_DANGEROUS_STEMS):
            raise SecurityViolationError(
                f"Security violation: double-extension executable name rejected: '{filename}'"
            )

        if len(raw_bytes) > cls.MAX_TXT_BYTES:
            raise SecurityViolationError(
                "Metin dosyası izin verilen 5 MB boyut sınırını aşıyor."
            )

        stripped_bom = (
            raw_bytes[3:] if raw_bytes.startswith(b"\xef\xbb\xbf") else raw_bytes
        )
        for sig, description in cls.DANGEROUS_SIGNATURES:
            if stripped_bom.startswith(sig):
                raise SecurityViolationError(
                    f"Security violation: {description} detected in '{filename}'"
                )
        for sig, description in cls.TXT_DISGUISED_SIGNATURES:
            if raw_bytes.startswith(sig) or stripped_bom.startswith(sig):
                raise SecurityViolationError(
                    f"Security violation: {description} detected in '{filename}'"
                )

        if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            try:
                decoded = raw_bytes.decode("utf-16")
            except UnicodeDecodeError as exc:
                raise SecurityViolationError(
                    f"Geçersiz UTF-16 metin kodlaması: '{filename}'"
                ) from exc
        else:
            try:
                decoded = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                if b"\x00" in raw_bytes:
                    raise SecurityViolationError(
                        f"Security violation: binary NULL byte detected in '{filename}'"
                    )
                try:
                    decoded = raw_bytes.decode("cp1254")
                except UnicodeDecodeError as exc:
                    raise SecurityViolationError(
                        f"Geçersiz metin karakter kodlaması: '{filename}'"
                    ) from exc

        if not decoded:
            raise SecurityViolationError("Metin dosyası boş (0 karakter).")

        for ch in decoded:
            code = ord(ch)
            if (code < 32 and ch not in ("\t", "\n", "\r", "\x0c")) or code == 0x7F:
                raise SecurityViolationError(
                    f"Security violation: binary control byte (0x{code:02x}) detected in '{filename}'"
                )

        return "txt"

    @classmethod
    def _validate_zip_office_container(
        cls, raw_bytes: bytes, filename: str, lower_fn: str
    ) -> str:
        """Inspect OOXML ZIP container (.docx/.pptx/.xlsx) in RAM for macros, bombs, and structure."""
        if not lower_fn.endswith((".docx", ".pptx", ".xlsx")):
            raise SecurityViolationError(
                f"ZIP container only permitted for .docx, .pptx, and .xlsx files, received: '{filename}'"
            )

        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                infos = zf.infolist()
                if len(infos) > cls.MAX_ZIP_ENTRIES:
                    raise SecurityViolationError(
                        f"ZIP container entry count exceeds safety limit ({cls.MAX_ZIP_ENTRIES})."
                    )

                normalized_members: set[str] = set()
                declared_total = 0
                actual_total = 0

                for info in infos:
                    member_name = info.filename
                    declared_total += max(0, int(info.file_size))
                    if declared_total > cls.MAX_ZIP_UNCOMPRESSED_BYTES:
                        raise SecurityViolationError(
                            f"ZIP container uncompressed size exceeds safety limit ({cls.MAX_ZIP_UNCOMPRESSED_BYTES} bytes)."
                        )

                    normalized = member_name.lower().replace("\\", "/").lstrip("/")
                    normalized_members.add(normalized)
                    parts = [p for p in normalized.split("/") if p]
                    basename = os.path.basename(normalized)

                    if (
                        basename in cls.MACRO_FILE_NAMES
                        or "vbaproject.bin" in normalized
                        or normalized.endswith(".vba")
                        or "vba" in parts
                        or "activex" in parts
                    ):
                        raise SecurityViolationError(
                            f"Dangerous macro/VBA/ActiveX project detected in container: '{member_name}'"
                        )

                    if normalized.endswith(cls.EMBEDDED_EXECUTABLE_EXTENSIONS):
                        raise SecurityViolationError(
                            f"Dangerous embedded executable detected in archive: '{member_name}'"
                        )

                    with zf.open(info) as member_stream:
                        while True:
                            chunk = member_stream.read(65536)
                            if not chunk:
                                break
                            actual_total += len(chunk)
                            if actual_total > cls.MAX_ZIP_UNCOMPRESSED_BYTES:
                                raise SecurityViolationError(
                                    f"ZIP container uncompressed size exceeds safety limit ({cls.MAX_ZIP_UNCOMPRESSED_BYTES} bytes)."
                                )

                if lower_fn.endswith(".docx"):
                    if "word/document.xml" not in normalized_members:
                        raise SecurityViolationError(
                            "Invalid DOCX container: missing required 'word/document.xml'"
                        )
                    return "docx"
                if lower_fn.endswith(".pptx"):
                    if "ppt/presentation.xml" not in normalized_members:
                        raise SecurityViolationError(
                            "Invalid PPTX container: missing required 'ppt/presentation.xml'"
                        )
                    return "pptx"
                if (
                    "[content_types].xml" not in normalized_members
                    or "xl/workbook.xml" not in normalized_members
                ):
                    raise SecurityViolationError(
                        "Geçersiz XLSX yapısı: gerekli '[Content_Types].xml' veya 'xl/workbook.xml' eksik."
                    )
                return "xlsx"
        except zipfile.BadZipFile as e:
            raise SecurityViolationError(
                f"Corrupted or invalid ZIP archive structure: {e}"
            ) from e

    @classmethod
    def validate_magic_bytes(cls, data: bytes | bytearray, filename: str) -> str:
        """
        Inspect raw file data magic bytes and archive structure.

        Args:
            data: Raw file payload bytes.
            filename: Original filename provided by client.

        Returns:
            The normalized detected file type ('pdf', 'docx', 'pptx', 'xlsx', 'txt').

        Raises:
            SecurityViolationError: If file is empty, dangerous, mismatched, or unsupported.
        """
        if not data or len(data) == 0:
            raise SecurityViolationError("File is empty (0 bytes).")

        if filename and "\x00" in filename:
            raise SecurityViolationError(
                "Security violation: NULL byte in filename rejected."
            )

        raw_bytes = bytes(data) if isinstance(data, (bytearray, memoryview)) else data

        # 1. Immediate rejection of known dangerous executable/script signatures
        for sig, description in cls.DANGEROUS_SIGNATURES:
            if raw_bytes.startswith(sig):
                raise SecurityViolationError(
                    f"Security violation: {description} detected in '{filename}'"
                )

        lower_fn = filename.lower().strip() if filename else ""
        basename = os.path.basename(lower_fn.replace("\\", "/"))

        # 2. Explicitly reject macro-enabled or legacy binary Excel spreadsheets
        if lower_fn.endswith(cls.MACRO_EXCEL_EXTENSIONS):
            raise SecurityViolationError(
                "Makro içerebilen Excel dosyaları (.xlsm/.xlsb) güvenlik nedeniyle kabul edilmez."
            )
        if lower_fn.endswith(cls.LEGACY_EXCEL_EXTENSIONS):
            raise SecurityViolationError(
                "Eski ikili .xls formatı desteklenmez; lütfen .xlsx olarak kaydedin."
            )

        # 2b. Plain Text (.txt) must be validated before PDF/ZIP checks so disguised binaries fail
        if lower_fn.endswith(".txt"):
            return cls._validate_txt_payload(raw_bytes, filename, basename)

        # 3. Check for PDF (%PDF-)
        if raw_bytes.startswith(b"%PDF-"):
            if lower_fn.endswith(
                (".exe", ".dll", ".so", ".bin", ".bat", ".cmd", ".vbs", ".ps1", ".sh")
            ):
                raise SecurityViolationError(
                    f"Executable file extension disguised as PDF: '{filename}'"
                )
            return "pdf"

        # 4. Check for ZIP container (PK\x03\x04) -> DOCX, PPTX, or XLSX
        if raw_bytes.startswith(b"PK\x03\x04"):
            return cls._validate_zip_office_container(raw_bytes, filename, lower_fn)

        # 5. Reject any other file signature or unknown format
        prefix = raw_bytes[:8]
        raise SecurityViolationError(
            f"Unsupported file format or invalid magic bytes ({prefix!r}) for: '{filename}'"
        )


# Convenience module-level function alias
validate_magic_bytes = FileSanitizer.validate_magic_bytes
validate_image_magic_bytes = FileSanitizer.validate_image_magic_bytes
