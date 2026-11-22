"""ZeroPrint RFC 3805 Printer-MIB SNMPv1/v2c Client & Supplies Monitor.

Zero external dependencies (Python stdlib only). Implements a hardened ASN.1 BER
codec, SNMPv2c/v1 UDP client with v2c->v1 fallback, RFC 3805 Printer-MIB parser
for toner cartridges and paper input trays, Windows port-to-IP resolution, and
a thread-safe TTL-cached SNMPSuppliesMonitor singleton.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Hardening & ASN.1 BER / SNMP Constants
# ---------------------------------------------------------------------------

MAX_PACKET_SIZE: int = 65535
MAX_BER_DEPTH: int = 16
MAX_OID_SUBIDS: int = 128

SNMP_VERSION_1: int = 0
SNMP_VERSION_2C: int = 1

TAG_INTEGER: int = 0x02
TAG_OCTET_STRING: int = 0x04
TAG_NULL: int = 0x05
TAG_OID: int = 0x06
TAG_SEQUENCE: int = 0x30
TAG_IPADDRESS: int = 0x40
TAG_COUNTER32: int = 0x41
TAG_GAUGE32: int = 0x42
TAG_TIMETICKS: int = 0x43
TAG_OPAQUE: int = 0x44
TAG_COUNTER64: int = 0x46
TAG_NOSUCHOBJECT: int = 0x80
TAG_NOSUCHINSTANCE: int = 0x81
TAG_ENDOFMIBVIEW: int = 0x82
TAG_GET_REQUEST: int = 0xA0
TAG_GET_NEXT_REQUEST: int = 0xA1
TAG_GET_RESPONSE: int = 0xA2

# RFC 3805 Printer-MIB & Host-Resources OIDs
OID_SYS_DESCR: str = "1.3.6.1.2.1.1.1.0"
OID_HR_DEVICE_DESCR: str = "1.3.6.1.2.1.25.3.2.1.3.1"
OID_MARKER_SUPPLIES_TABLE: str = "1.3.6.1.2.1.43.11.1.1"
OID_MARKER_COLORANT_VALUE: str = "1.3.6.1.2.1.43.12.1.1.4"
OID_INPUT_TRAY_TABLE: str = "1.3.6.1.2.1.43.8.2.1"

# prtMarkerSuppliesType values representing actual toner/ink consumables
_TONER_SUPPLY_TYPES: frozenset[int] = frozenset({3, 5, 6, 15, 21})

_NON_TONER_DESC_RE = re.compile(
    r"\b(fuser|drum|belt|maintenance|waste|at[ıi]k|f[ıi]r[ıi]n|bant|"
    r"imaging\s+unit|transfer\s+unit|photoconductor|opc|staple|cleaner|roller)\b",
    re.IGNORECASE,
)

_TONER_DESC_RE = re.compile(
    r"\b(toner|ink|m[üu]rekkep|cyan|magenta|yellow|black|"
    r"siyah|mavi|k[ıi]rm[ıi]z[ıi]|sar[ıi]|camg[öo]be[ğg]i|eflatun)\b",
    re.IGNORECASE,
)

_LOCAL_PORT_PREFIXES: tuple[str, ...] = (
    "usb",
    "lpt",
    "com",
    "file:",
    "portprompt:",
    "nul:",
    "shrfax:",
    "ts0",
    "fax:",
)

_LOCAL_PORT_SUBSTRINGS: tuple[str, ...] = (
    "xps",
    "onenote",
    "pdf",
    "microsoft",
    "nul:",
    "portprompt:",
    "shrfax:",
)

_IPV4_EXTRACT_RE = re.compile(r"(?:^|[^0-9.])((?:\d{1,3}\.){3}\d{1,3})(?:[^0-9.]|$)")

_DEFAULT_CONFIG_PATH = Path("data/snmp_config.json")


class SNMPDecodeError(ValueError):
    """Raised when an SNMP or ASN.1 BER payload is malformed or unsafe."""


class SNMPError(RuntimeError):
    """Raised on SNMP transport, timeout, or protocol failure."""


@dataclass(frozen=True)
class SNMPVarBind:
    """Single decoded SNMP variable binding."""

    oid: str
    tag: int
    value: Any


@dataclass(frozen=True)
class SNMPResponse:
    """Decoded SNMPv1/v2c GetResponse PDU."""

    version: int
    community: str
    request_id: int
    error_status: int
    error_index: int
    varbinds: list[SNMPVarBind]


# ---------------------------------------------------------------------------
# ASN.1 BER Codec
# ---------------------------------------------------------------------------


def encode_length(length: int) -> bytes:
    """Encode a non-negative BER definite length field."""
    if isinstance(length, bool) or not isinstance(length, int) or length < 0:
        raise ValueError(f"BER length must be a non-negative integer, got {length!r}")
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _encode_tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + encode_length(len(value)) + value


def _encode_integer(value: int, tag: int = TAG_INTEGER) -> bytes:
    if value == 0:
        body = b"\x00"
    else:
        length = (value.bit_length() + 8) // 8
        body = value.to_bytes(length, "big", signed=True)
        # Strip redundant leading sign bytes while keeping minimal two's complement
        while len(body) > 1 and (
            (body[0] == 0x00 and (body[1] & 0x80) == 0)
            or (body[0] == 0xFF and (body[1] & 0x80) != 0)
        ):
            body = body[1:]
    return _encode_tlv(tag, body)


def _encode_vlq(value: int) -> bytes:
    if value < 0:
        raise ValueError(f"OID sub-identifier must be non-negative, got {value}")
    if value == 0:
        return b"\x00"
    parts: list[int] = []
    n = value
    while n > 0:
        parts.append(n & 0x7F)
        n >>= 7
    parts.reverse()
    out = bytearray()
    for idx, part in enumerate(parts):
        if idx < len(parts) - 1:
            out.append(part | 0x80)
        else:
            out.append(part)
    return bytes(out)


def _parse_oid_parts(oid: str | tuple[int, ...] | list[int]) -> tuple[int, ...]:
    if isinstance(oid, str):
        cleaned = oid.strip().lstrip(".")
        if not cleaned:
            raise ValueError("OID string cannot be empty")
        try:
            parts = tuple(int(p) for p in cleaned.split("."))
        except ValueError as exc:
            raise ValueError(f"Invalid OID string: {oid!r}") from exc
    else:
        parts = tuple(int(p) for p in oid)

    if len(parts) < 2 or len(parts) > MAX_OID_SUBIDS:
        raise ValueError(f"OID must have 2..{MAX_OID_SUBIDS} arcs, got {len(parts)}")
    if parts[0] not in (0, 1, 2):
        raise ValueError(f"Invalid root OID arc {parts[0]}")
    if parts[0] < 2 and not (0 <= parts[1] <= 39):
        raise ValueError(f"Invalid second OID arc {parts[1]} for root {parts[0]}")
    if any(p < 0 for p in parts):
        raise ValueError(f"OID arcs cannot be negative: {parts}")
    return parts


def encode_oid(oid: str | tuple[int, ...] | list[int]) -> bytes:
    """Encode an OID string (e.g. '1.3.6.1.2.1.43') into BER OID value bytes."""
    parts = _parse_oid_parts(oid)
    out = bytearray(_encode_vlq(40 * parts[0] + parts[1]))
    for arc in parts[2:]:
        out.extend(_encode_vlq(arc))
    return bytes(out)


def decode_oid(data: bytes) -> str:
    """Decode BER OID value bytes into dotted-decimal OID string."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise SNMPDecodeError("OID payload must be bytes-like")
    raw = bytes(data)
    if not raw:
        raise SNMPDecodeError("Empty OID payload")

    subids: list[int] = []
    idx = 0
    while idx < len(raw):
        if len(subids) >= MAX_OID_SUBIDS:
            raise SNMPDecodeError("OID exceeds maximum arc count")
        val = 0
        byte_count = 0
        # Guard against non-minimal VLQ encoding (leading 0x80)
        if raw[idx] == 0x80:
            raise SNMPDecodeError("Non-minimal VLQ encoding in OID")
        while True:
            if idx >= len(raw):
                raise SNMPDecodeError("Truncated VLQ sub-identifier in OID")
            b = raw[idx]
            idx += 1
            byte_count += 1
            if byte_count > 8:
                raise SNMPDecodeError("OID sub-identifier overflows 64-bit limit")
            val = (val << 7) | (b & 0x7F)
            if (b & 0x80) == 0:
                break
        subids.append(val)

    first = subids[0]
    if first < 40:
        arc0, arc1 = 0, first
    elif first < 80:
        arc0, arc1 = 1, first - 40
    else:
        arc0, arc1 = 2, first - 80

    arcs = [arc0, arc1, *subids[1:]]
    return ".".join(str(a) for a in arcs)


def decode_tlv(
    data: bytes | bytearray | memoryview,
    offset: int = 0,
    depth: int = 0,
) -> tuple[int, bytes, int]:
    """Safely decode a single ASN.1 BER TLV element with depth and bounds guards.

    Returns:
        (tag, value_bytes, next_offset)
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise SNMPDecodeError("BER input must be bytes-like")
    total_len = len(data)
    if total_len > MAX_PACKET_SIZE:
        raise SNMPDecodeError(
            f"SNMP packet size {total_len} exceeds maximum {MAX_PACKET_SIZE}"
        )
    if depth < 0 or depth > MAX_BER_DEPTH:
        raise SNMPDecodeError(
            f"ASN.1 BER nesting depth {depth} exceeds MAX_BER_DEPTH={MAX_BER_DEPTH}"
        )
    if offset < 0 or offset >= total_len:
        raise SNMPDecodeError("Truncated TLV header")

    tag = data[offset]
    if (tag & 0x1F) == 0x1F:
        raise SNMPDecodeError("Unsupported multi-byte BER tag")
    if offset + 1 >= total_len:
        raise SNMPDecodeError("Truncated TLV length byte")

    len_byte = data[offset + 1]
    if len_byte < 0x80:
        length = len_byte
        val_start = offset + 2
    elif len_byte == 0x80:
        raise SNMPDecodeError("Indefinite BER length is not allowed")
    else:
        num_octets = len_byte & 0x7F
        if num_octets > 4:
            raise SNMPDecodeError("BER length field exceeds 4 octets")
        if offset + 2 + num_octets > total_len:
            raise SNMPDecodeError("Truncated multi-byte BER length")
        length = int.from_bytes(data[offset + 2 : offset + 2 + num_octets], "big")
        val_start = offset + 2 + num_octets

    if length < 0 or length > MAX_PACKET_SIZE or (val_start + length) > total_len:
        raise SNMPDecodeError("Malformed or out-of-bounds TLV length")

    value = bytes(data[val_start : val_start + length])
    next_offset = val_start + length

    # Recursively validate constructed containers against MAX_BER_DEPTH
    if (tag & 0x20) != 0:
        child_offset = 0
        while child_offset < len(value):
            _, _, next_child = decode_tlv(value, offset=child_offset, depth=depth + 1)
            if next_child <= child_offset:
                raise SNMPDecodeError("Zero-progress BER container element")
            child_offset = next_child

    return tag, value, next_offset


def _decode_sequence_items(
    data: bytes,
    depth: int,
) -> list[tuple[int, bytes]]:
    """Decode all TLVs inside a constructed BER sequence body."""
    items: list[tuple[int, bytes]] = []
    offset = 0
    while offset < len(data):
        tag, val, next_offset = decode_tlv(data, offset=offset, depth=depth)
        if next_offset <= offset:
            raise SNMPDecodeError("Zero-progress BER sequence")
        items.append((tag, val))
        offset = next_offset
    return items


def _decode_integer(value: bytes) -> int:
    if not value or len(value) > 8:
        raise SNMPDecodeError("Malformed BER INTEGER length")
    return int.from_bytes(value, "big", signed=True)


def _decode_unsigned_integer(value: bytes) -> int:
    if not value or len(value) > 9:
        raise SNMPDecodeError("Malformed BER unsigned integer length")
    return int.from_bytes(value, "big", signed=False)


def _decode_varbind_value(tag: int, value: bytes) -> Any:
    if tag == TAG_INTEGER:
        return _decode_integer(value)
    if tag in (TAG_COUNTER32, TAG_GAUGE32, TAG_TIMETICKS, TAG_COUNTER64):
        return _decode_unsigned_integer(value)
    if tag == TAG_OCTET_STRING:
        return value.rstrip(b"\x00").decode("utf-8", errors="replace").strip()
    if tag == TAG_OID:
        return decode_oid(value)
    if tag == TAG_IPADDRESS:
        if len(value) != 4:
            raise SNMPDecodeError("Malformed BER IpAddress")
        return ".".join(str(b) for b in value)
    if tag in (TAG_NULL, TAG_NOSUCHOBJECT, TAG_NOSUCHINSTANCE, TAG_ENDOFMIBVIEW):
        return None
    return value


def _build_pdu_packet(
    pdu_tag: int,
    oids: str | list[str] | tuple[str, ...],
    community: str = "public",
    request_id: int = 1,
    version: int = SNMP_VERSION_2C,
) -> bytes:
    oid_list = [oids] if isinstance(oids, str) else list(oids)
    if not oid_list:
        raise ValueError("At least one OID is required")
    if version not in (SNMP_VERSION_1, SNMP_VERSION_2C):
        raise ValueError(f"Unsupported SNMP version: {version}")

    varbinds_bytes = bytearray()
    for oid in oid_list:
        oid_tlv = _encode_tlv(TAG_OID, encode_oid(oid))
        null_tlv = _encode_tlv(TAG_NULL, b"")
        varbinds_bytes.extend(_encode_tlv(TAG_SEQUENCE, oid_tlv + null_tlv))

    varbind_list_tlv = _encode_tlv(TAG_SEQUENCE, bytes(varbinds_bytes))
    pdu_body = (
        _encode_integer(int(request_id))
        + _encode_integer(0)
        + _encode_integer(0)
        + varbind_list_tlv
    )
    pdu_tlv = _encode_tlv(pdu_tag, pdu_body)
    validated_comm = validate_snmp_community(community)
    comm_bytes = validated_comm.encode("ascii")
    msg_body = (
        _encode_integer(version) + _encode_tlv(TAG_OCTET_STRING, comm_bytes) + pdu_tlv
    )
    packet = _encode_tlv(TAG_SEQUENCE, msg_body)
    if len(packet) > MAX_PACKET_SIZE:
        raise ValueError("Encoded SNMP packet exceeds MAX_PACKET_SIZE")
    return packet


def build_get_request(
    oids: str | list[str] | tuple[str, ...],
    community: str = "public",
    request_id: int = 1,
    version: int = SNMP_VERSION_2C,
) -> bytes:
    """Build an SNMPv1 or SNMPv2c GetRequest packet."""
    return _build_pdu_packet(
        TAG_GET_REQUEST,
        oids=oids,
        community=community,
        request_id=request_id,
        version=version,
    )


def build_get_next_request(
    oids: str | list[str] | tuple[str, ...],
    community: str = "public",
    request_id: int = 1,
    version: int = SNMP_VERSION_2C,
) -> bytes:
    """Build an SNMPv1 or SNMPv2c GetNextRequest packet."""
    return _build_pdu_packet(
        TAG_GET_NEXT_REQUEST,
        oids=oids,
        community=community,
        request_id=request_id,
        version=version,
    )


def parse_snmp_response(
    packet: bytes,
    expected_request_id: int | None = None,
) -> SNMPResponse:
    """Parse and validate an SNMPv1/v2c GetResponse packet."""
    if not isinstance(packet, (bytes, bytearray, memoryview)):
        raise SNMPDecodeError("SNMP response packet must be bytes-like")
    raw = bytes(packet)
    if not raw:
        raise SNMPDecodeError("Empty SNMP response packet")

    outer_tag, outer_body, next_off = decode_tlv(raw, offset=0, depth=0)
    if outer_tag != TAG_SEQUENCE:
        raise SNMPDecodeError(f"Expected outer SEQUENCE (0x30), got 0x{outer_tag:02x}")
    if next_off != len(raw):
        raise SNMPDecodeError("Trailing bytes after SNMP message SEQUENCE")

    top_items = _decode_sequence_items(outer_body, depth=1)
    if len(top_items) != 3:
        raise SNMPDecodeError(f"Expected 3 top-level SNMP fields, got {len(top_items)}")

    ver_tag, ver_val = top_items[0]
    comm_tag, comm_val = top_items[1]
    pdu_tag, pdu_val = top_items[2]

    if ver_tag != TAG_INTEGER:
        raise SNMPDecodeError("SNMP version field is not INTEGER")
    version = _decode_integer(ver_val)
    if version not in (SNMP_VERSION_1, SNMP_VERSION_2C):
        raise SNMPDecodeError(f"Unsupported SNMP response version: {version}")

    if comm_tag != TAG_OCTET_STRING:
        raise SNMPDecodeError("SNMP community field is not OCTET STRING")
    community = comm_val.decode("utf-8", errors="replace")

    if pdu_tag != TAG_GET_RESPONSE:
        raise SNMPDecodeError(f"Expected GetResponse PDU (0xA2), got 0x{pdu_tag:02x}")

    pdu_items = _decode_sequence_items(pdu_val, depth=2)
    if len(pdu_items) != 4:
        raise SNMPDecodeError(f"Expected 4 PDU fields, got {len(pdu_items)}")

    req_tag, req_val = pdu_items[0]
    err_stat_tag, err_stat_val = pdu_items[1]
    err_idx_tag, err_idx_val = pdu_items[2]
    vbl_tag, vbl_val = pdu_items[3]

    if (
        req_tag != TAG_INTEGER
        or err_stat_tag != TAG_INTEGER
        or err_idx_tag != TAG_INTEGER
    ):
        raise SNMPDecodeError("Malformed PDU header integer fields")

    request_id = _decode_integer(req_val)
    if expected_request_id is not None and request_id != expected_request_id:
        raise SNMPDecodeError(
            f"SNMP request_id mismatch: expected {expected_request_id}, got {request_id}"
        )

    error_status = _decode_integer(err_stat_val)
    error_index = _decode_integer(err_idx_val)

    if vbl_tag != TAG_SEQUENCE:
        raise SNMPDecodeError("VarBindList is not a SEQUENCE")

    vb_entries = _decode_sequence_items(vbl_val, depth=3)
    varbinds: list[SNMPVarBind] = []
    for vb_tag, vb_body in vb_entries:
        if vb_tag != TAG_SEQUENCE:
            raise SNMPDecodeError("VarBind entry is not a SEQUENCE")
        pair = _decode_sequence_items(vb_body, depth=4)
        if len(pair) != 2:
            raise SNMPDecodeError(f"VarBind must contain 2 items, got {len(pair)}")
        oid_tag, oid_bytes = pair[0]
        val_tag, val_bytes = pair[1]
        if oid_tag != TAG_OID:
            raise SNMPDecodeError("VarBind name is not OBJECT IDENTIFIER")
        oid_str = decode_oid(oid_bytes)
        decoded_val = _decode_varbind_value(val_tag, val_bytes)
        varbinds.append(SNMPVarBind(oid=oid_str, tag=val_tag, value=decoded_val))

    return SNMPResponse(
        version=version,
        community=community,
        request_id=request_id,
        error_status=error_status,
        error_index=error_index,
        varbinds=varbinds,
    )


# ---------------------------------------------------------------------------
# IP, Printer Name & Community Validation
# ---------------------------------------------------------------------------

_RFC1918_NETWORKS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
_LINK_LOCAL_NETWORK: ipaddress.IPv4Network = ipaddress.IPv4Network("169.254.0.0/16")
_TEST_NET_NETWORKS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
)


def validate_printer_name(printer_name: str) -> str:
    """Validate a printer name (non-empty, max 256 chars, no control characters)."""
    if not isinstance(printer_name, str):
        raise TypeError("printer_name must be a string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in printer_name):
        raise ValueError("printer_name contains invalid control characters")
    cleaned = printer_name.strip()
    if not cleaned:
        raise ValueError("printer_name cannot be empty")
    if len(cleaned) > 256:
        raise ValueError("printer_name exceeds maximum length of 256 characters")
    return cleaned


def validate_snmp_community(community: str) -> str:
    """Validate an SNMP community string (1..64 printable ASCII 0x20..0x7E chars)."""
    if not isinstance(community, str):
        raise TypeError("SNMP community must be a string")
    if any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in community):
        raise ValueError("SNMP community must contain only printable ASCII characters")
    cleaned = community.strip()
    if not cleaned or len(cleaned) > 64:
        raise ValueError("SNMP community must be 1 to 64 characters long")
    return cleaned


def validate_snmp_host(host: str, *, allow_loopback: bool = False) -> str:
    """Validate an SNMP target IPv4 address against SSRF and unsafe addresses.

    Rejects non-IPv4 strings, 0.0.0.0, multicast, broadcast, reserved, RFC 5737
    TEST-NET documentation blocks, and public IPv4 addresses. Permits only
    RFC 1918 LAN private and RFC 3927 link-local IPv4 addresses (plus loopback
    127.0.0.0/8 only when `allow_loopback=True` or `ZEROPRINT_SNMP_ALLOW_LOOPBACK=1`).
    """
    if not isinstance(host, str) or not host.strip():
        raise ValueError("SNMP host IP cannot be empty")
    candidate = host.strip()
    try:
        addr = ipaddress.IPv4Address(candidate)
    except ValueError as exc:
        raise ValueError(f"Invalid IPv4 address for SNMP: {host!r}") from exc

    if addr.is_unspecified:
        raise ValueError(f"Unspecified IPv4 address is not allowed: {candidate}")
    if addr.is_multicast:
        raise ValueError(f"Multicast IPv4 address is not allowed: {candidate}")
    if str(addr) == "255.255.255.255":
        raise ValueError(f"Broadcast IPv4 address is not allowed: {candidate}")

    env_loopback = os.environ.get("ZEROPRINT_SNMP_ALLOW_LOOPBACK", "").strip() == "1"
    if addr.is_loopback:
        if allow_loopback or env_loopback:
            return str(addr)
        raise ValueError(f"Loopback IPv4 address is not allowed: {candidate}")

    if addr.is_reserved or any(addr in net for net in _TEST_NET_NETWORKS):
        raise ValueError(
            f"Reserved or documentation IPv4 address is not allowed: {candidate}"
        )

    if not (
        any(addr in net for net in _RFC1918_NETWORKS) or addr in _LINK_LOCAL_NETWORK
    ):
        raise ValueError(
            f"Only RFC 1918 private LAN or link-local IPv4 addresses are allowed: {candidate}"
        )

    return str(addr)


# ---------------------------------------------------------------------------
# SNMPv1 / v2c UDP Client
# ---------------------------------------------------------------------------

_req_id_lock = threading.Lock()
_req_id_counter = 1000


def _next_request_id() -> int:
    global _req_id_counter
    with _req_id_lock:
        _req_id_counter = (_req_id_counter + 1) & 0x7FFFFFFF
        if _req_id_counter == 0:
            _req_id_counter = 1
        return _req_id_counter


def _oid_tuple(oid: str) -> tuple[int, ...]:
    return tuple(int(x) for x in oid.strip().lstrip(".").split("."))


def _oid_under_prefix(oid_t: tuple[int, ...], base_t: tuple[int, ...]) -> bool:
    return len(oid_t) >= len(base_t) and oid_t[: len(base_t)] == base_t


def _send_snmp_udp(
    sock: socket.socket,
    host: str,
    port: int,
    packet: bytes,
    expected_req_id: int,
    timeout: float,
    retries: int,
) -> SNMPResponse:
    last_exc: Exception | None = None
    attempts = max(1, int(retries) + 1)
    for _ in range(attempts):
        try:
            sock.sendto(packet, (host, port))
            deadline = time.monotonic() + max(0.05, float(timeout))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("SNMP request timed out")
                sock.settimeout(remaining)
                raw, _addr = sock.recvfrom(MAX_PACKET_SIZE)
                try:
                    return parse_snmp_response(raw, expected_request_id=expected_req_id)
                except SNMPDecodeError as dec_exc:
                    # Ignore stray/mismatched-reqid packets until deadline
                    last_exc = dec_exc
                    continue
        except (TimeoutError, OSError) as exc:
            last_exc = exc
    raise SNMPError(
        f"SNMP UDP query failed for {host}:{port}: {last_exc}"
    ) from last_exc


def snmp_get(
    host: str,
    oids: str | list[str] | tuple[str, ...],
    community: str = "public",
    port: int = 161,
    timeout: float = 0.65,
    retries: int = 1,
    *,
    allow_loopback: bool = True,
) -> dict[str, Any]:
    """Query one or more scalar OIDs using SNMPv2c with SNMPv1 fallback."""
    target_ip = validate_snmp_host(host, allow_loopback=allow_loopback)
    oid_list = [oids] if isinstance(oids, str) else list(oids)
    if not oid_list:
        return {}

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for version in (SNMP_VERSION_2C, SNMP_VERSION_1):
            req_id = _next_request_id()
            pkt = build_get_request(
                oid_list,
                community=community,
                request_id=req_id,
                version=version,
            )
            try:
                resp = _send_snmp_udp(
                    sock, target_ip, port, pkt, req_id, timeout, retries
                )
            except SNMPError:
                if version == SNMP_VERSION_2C:
                    continue
                raise

            if resp.error_status != 0:
                if version == SNMP_VERSION_2C:
                    continue
                return {}

            out: dict[str, Any] = {}
            for vb in resp.varbinds:
                if (
                    vb.tag
                    not in (TAG_NOSUCHOBJECT, TAG_NOSUCHINSTANCE, TAG_ENDOFMIBVIEW)
                    and vb.value is not None
                ):
                    out[vb.oid] = vb.value
            return out

    return {}


def _walk_with_version(
    sock: socket.socket,
    target_ip: str,
    port: int,
    base_oid: str,
    community: str,
    version: int,
    timeout: float,
    retries: int,
    max_varbinds: int,
) -> dict[str, Any]:
    base_t = _oid_tuple(base_oid)
    current_oid = base_oid.strip().lstrip(".")
    current_t = base_t
    results: dict[str, Any] = {}

    for step in range(max(1, int(max_varbinds))):
        req_id = _next_request_id()
        pkt = build_get_next_request(
            current_oid,
            community=community,
            request_id=req_id,
            version=version,
        )
        resp = _send_snmp_udp(sock, target_ip, port, pkt, req_id, timeout, retries)

        if resp.error_status != 0:
            # In SNMPv1, error_status=2 (noSuchName) on later steps means end of MIB
            if version == SNMP_VERSION_1 and resp.error_status == 2 and step > 0:
                break
            if step == 0:
                raise SNMPError(
                    f"SNMP error_status={resp.error_status} at step 0 (v{version})"
                )
            break

        if not resp.varbinds:
            break

        vb = resp.varbinds[0]
        if vb.tag in (TAG_ENDOFMIBVIEW, TAG_NOSUCHOBJECT, TAG_NOSUCHINSTANCE):
            break

        resp_t = _oid_tuple(vb.oid)
        # Strict loop and subtree guards
        if resp_t <= current_t:
            logger.warning(
                "SNMP walk loop detected on %s: %s <= %s",
                target_ip,
                vb.oid,
                current_oid,
            )
            break
        if not _oid_under_prefix(resp_t, base_t):
            break

        results[vb.oid] = vb.value
        current_oid = vb.oid
        current_t = resp_t

    return results


def snmp_walk(
    host: str,
    base_oid: str,
    community: str = "public",
    port: int = 161,
    timeout: float = 0.65,
    retries: int = 1,
    max_varbinds: int = 64,
    *,
    allow_loopback: bool = True,
) -> dict[str, Any]:
    """Walk an SNMP subtree using GetNext, trying SNMPv2c then falling back to SNMPv1."""
    target_ip = validate_snmp_host(host, allow_loopback=allow_loopback)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            return _walk_with_version(
                sock,
                target_ip,
                port,
                base_oid,
                community,
                SNMP_VERSION_2C,
                timeout,
                retries,
                max_varbinds,
            )
        except SNMPError as v2_exc:
            logger.debug(
                "SNMPv2c walk failed for %s (%s), falling back to SNMPv1: %s",
                target_ip,
                base_oid,
                v2_exc,
            )
            return _walk_with_version(
                sock,
                target_ip,
                port,
                base_oid,
                community,
                SNMP_VERSION_1,
                timeout,
                retries,
                max_varbinds,
            )


# ---------------------------------------------------------------------------
# RFC 3805 Printer-MIB Parser
# ---------------------------------------------------------------------------


def _safe_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return None


def _detect_toner_color(description: str, colorant: str = "") -> str:
    combined = f"{description} {colorant}".lower()
    if re.search(r"\b(cyan|mavi|camg[öo]be[ğg]i|camgobegi|bleu)\b", combined):
        return "cyan"
    if re.search(
        r"\b(magenta|k[ıi]rm[ıi]z[ıi]|kirmizi|eflatun|pembe|rouge)\b", combined
    ):
        return "magenta"
    if re.search(r"\b(yellow|sar[ıi]|sari|jaune|gelb)\b", combined):
        return "yellow"
    if re.search(r"\b(black|siyah|mono|monochrome|bk|k|noir|schwarz)\b", combined):
        return "black"
    return "other"


def _row_sort_key(row_key: str) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in row_key.split("."))
    except ValueError:
        return (0,)


def _extract_table_rows(
    oid_map: dict[str, Any],
    table_prefix: str,
) -> dict[str, dict[int, Any]]:
    prefix_dot = table_prefix.strip().lstrip(".") + "."
    rows: dict[str, dict[int, Any]] = {}
    for oid, val in oid_map.items():
        norm_oid = oid.strip().lstrip(".")
        if not norm_oid.startswith(prefix_dot):
            continue
        remainder = norm_oid[len(prefix_dot) :]
        parts = remainder.split(".", 1)
        if len(parts) != 2:
            continue
        try:
            col = int(parts[0])
        except ValueError:
            continue
        row_key = parts[1]
        rows.setdefault(row_key, {})[col] = val
    return rows


def parse_printer_mib(
    supplies_oids: dict[str, Any] | None = None,
    tray_oids: dict[str, Any] | None = None,
    colorant_oids: dict[str, Any] | None = None,
    *,
    sys_descr: str | None = None,
    hr_device_descr: str | None = None,
) -> dict[str, Any]:
    """Parse RFC 3805 Printer-MIB walked OID tables into normalized supplies telemetry."""
    supplies_map = supplies_oids or {}
    tray_map = tray_oids or {}
    colorant_map = colorant_oids or {}

    # Map colorant row keys (e.g. "1.1" or "1") to colorant string
    colorants: dict[str, str] = {}
    col_prefix = OID_MARKER_COLORANT_VALUE + "."
    for oid, val in colorant_map.items():
        norm = oid.strip().lstrip(".")
        if norm.startswith(col_prefix) and val is not None:
            colorants[norm[len(col_prefix) :]] = str(val).strip()

    # 1. Parse Marker Supplies (1.3.6.1.2.1.43.11.1.1)
    supply_rows = _extract_table_rows(supplies_map, OID_MARKER_SUPPLIES_TABLE)
    cartridges: list[dict[str, Any]] = []
    waste: list[dict[str, Any]] = []

    for seq_idx, row_key in enumerate(sorted(supply_rows, key=_row_sort_key), start=1):
        cols = supply_rows[row_key]
        supply_class = _safe_int(cols.get(4))
        supply_type = _safe_int(cols.get(5))
        desc = str(cols.get(6) or "").strip()
        max_cap = _safe_int(cols.get(8))
        level = _safe_int(cols.get(9))
        colorant_idx = _safe_int(cols.get(3))

        row_parts = row_key.split(".")
        try:
            idx_num = int(row_parts[-1])
        except ValueError:
            idx_num = seq_idx

        # Resolve optional colorant name
        colorant_name = ""
        if colorant_idx is not None:
            if len(row_parts) >= 2:
                hr_idx = row_parts[0]
                colorant_name = colorants.get(f"{hr_idx}.{colorant_idx}", "")
            if not colorant_name:
                colorant_name = colorants.get(str(colorant_idx), "")
        if not colorant_name:
            colorant_name = colorants.get(row_key, "")

        # Compute level/percent/state according to RFC 3805
        if level == -3:
            percent: float | None = None
            state = "ok_unknown"
        elif level == 0:
            percent = 0.0
            state = "empty"
        elif max_cap is not None and max_cap > 0 and level is not None and level > 0:
            percent = round(min(100.0, max(0.0, (level / max_cap) * 100.0)), 1)
            state = "exact"
        else:
            percent = None
            state = "unknown"

        # Class == 4 -> receptacle (waste toner box); never mix into toner percentages
        if supply_class == 4:
            waste.append(
                {
                    "index": idx_num,
                    "name": desc or f"Atık Kutusu {idx_num}",
                    "level": level,
                    "max_capacity": max_cap,
                    "percent": percent,
                    "state": state,
                }
            )
            continue

        # Exclude fuser, drum, belt, maintenance, waste even if description contains "toner"
        if desc and _NON_TONER_DESC_RE.search(desc):
            if (
                "waste" in desc.lower()
                or "atık" in desc.lower()
                or "atik" in desc.lower()
            ):
                waste.append(
                    {
                        "index": idx_num,
                        "name": desc,
                        "level": level,
                        "max_capacity": max_cap,
                        "percent": percent,
                        "state": state,
                    }
                )
            continue

        # Accept only toner/ink types, or unknown/missing type if description indicates toner/ink
        if supply_type is not None:
            if supply_type not in _TONER_SUPPLY_TYPES:
                if supply_type in (1, 2) and desc and _TONER_DESC_RE.search(desc):
                    pass
                else:
                    continue
        else:
            if not (desc and _TONER_DESC_RE.search(desc)):
                continue

        color = _detect_toner_color(desc, colorant_name)
        cartridges.append(
            {
                "index": idx_num,
                "name": desc or f"Kartuş {idx_num}",
                "color": color,
                "percent": percent,
                "level": level,
                "max_capacity": max_cap,
                "state": state,
            }
        )

    # Aggregate mono (black) & color (C/M/Y bottleneck)
    black_known = [
        c for c in cartridges if c["color"] == "black" and c["percent"] is not None
    ]
    toner_mono: dict[str, Any] | None = None
    if black_known:
        worst_k = min(black_known, key=lambda c: float(c["percent"]))
        k_cap = (
            int(worst_k["max_capacity"]) if (worst_k["max_capacity"] or 0) > 0 else 100
        )
        k_rem = (
            int(worst_k["level"])
            if (worst_k["level"] is not None and worst_k["level"] >= 0)
            else round(float(worst_k["percent"]))
        )
        toner_mono = {
            "percent": float(worst_k["percent"]),
            "remaining": max(0, k_rem),
            "capacity": k_cap,
        }

    cmy_known = [
        c
        for c in cartridges
        if c["color"] in ("cyan", "magenta", "yellow") and c["percent"] is not None
    ]
    toner_color: dict[str, Any] | None = None
    if cmy_known:
        worst_cmy = min(cmy_known, key=lambda c: float(c["percent"]))
        c_cap = (
            int(worst_cmy["max_capacity"])
            if (worst_cmy["max_capacity"] or 0) > 0
            else 100
        )
        c_rem = (
            int(worst_cmy["level"])
            if (worst_cmy["level"] is not None and worst_cmy["level"] >= 0)
            else round(float(worst_cmy["percent"]))
        )
        toner_color = {
            "percent": float(worst_cmy["percent"]),
            "remaining": max(0, c_rem),
            "capacity": c_cap,
        }

    # 2. Parse Input Trays (1.3.6.1.2.1.43.8.2.1)
    tray_rows = _extract_table_rows(tray_map, OID_INPUT_TRAY_TABLE)
    trays: list[dict[str, Any]] = []

    for seq_idx, row_key in enumerate(sorted(tray_rows, key=_row_sort_key), start=1):
        cols = tray_rows[row_key]
        max_cap = _safe_int(cols.get(9))
        level = _safe_int(cols.get(10))
        media_raw = cols.get(12)
        name_raw = cols.get(13)
        desc_raw = cols.get(18)

        row_parts = row_key.split(".")
        try:
            idx_num = int(row_parts[-1])
        except ValueError:
            idx_num = seq_idx

        tray_name = str(name_raw or desc_raw or f"Tepsi {idx_num}").strip()
        media_name = str(media_raw).strip() if media_raw else None

        if level == 0:
            t_state = "empty"
            t_percent: float | None = 0.0
        elif max_cap is not None and max_cap > 0 and level is not None and level > 0:
            t_state = "exact"
            t_percent = round(min(100.0, max(0.0, (level / max_cap) * 100.0)), 1)
        elif level == -3:
            t_state = "has_paper"
            t_percent = None
        else:
            t_state = "unknown"
            t_percent = None

        trays.append(
            {
                "index": idx_num,
                "name": tray_name,
                "media": media_name,
                "level": level,
                "max_capacity": max_cap,
                "percent": t_percent,
                "state": t_state,
            }
        )

    exact_or_empty_trays = [t for t in trays if t["state"] in ("exact", "empty")]
    paper_exact = len(exact_or_empty_trays) > 0
    paper_capacity: int | None = None
    paper_remaining: int | None = None
    paper_percent: float | None = None
    if paper_exact:
        total_cap = sum(
            int(t["max_capacity"])
            for t in exact_or_empty_trays
            if t["max_capacity"] is not None and t["max_capacity"] > 0
        )
        total_rem = sum(
            max(0, int(t["level"]))
            for t in exact_or_empty_trays
            if t["level"] is not None and t["level"] >= 0
        )
        paper_capacity = total_cap
        paper_remaining = total_rem
        paper_percent = (
            round(min(100.0, max(0.0, (total_rem / total_cap) * 100.0)), 1)
            if total_cap > 0
            else 0.0
        )

    model: str | None = None
    if hr_device_descr and str(hr_device_descr).strip():
        model = str(hr_device_descr).strip()
    elif sys_descr and str(sys_descr).strip():
        model = str(sys_descr).strip()

    has_data = bool(cartridges or waste or trays or model)

    return {
        "available": has_data,
        "model": model,
        "toner_mono": toner_mono,
        "toner_color": toner_color,
        "cartridges": cartridges,
        "waste": waste,
        "trays": trays,
        "paper_exact": paper_exact,
        "paper_capacity": paper_capacity,
        "paper_remaining": paper_remaining,
        "paper_percent": paper_percent,
    }


def query_printer_snmp(
    host: str,
    community: str = "public",
    port: int = 161,
    timeout: float = 0.65,
    retries: int = 1,
    *,
    allow_loopback: bool = True,
) -> dict[str, Any]:
    """Query a network printer via SNMPv2c/v1 and parse its RFC 3805 Printer-MIB."""
    queried_at = time.time()
    try:
        target_ip = validate_snmp_host(host, allow_loopback=allow_loopback)
    except ValueError as exc:
        return {
            "available": False,
            "model": None,
            "toner_mono": None,
            "toner_color": None,
            "cartridges": [],
            "waste": [],
            "trays": [],
            "paper_exact": False,
            "paper_capacity": None,
            "paper_remaining": None,
            "paper_percent": None,
            "queried_at": queried_at,
            "error": str(exc),
        }

    try:
        supplies_oids = snmp_walk(
            target_ip,
            OID_MARKER_SUPPLIES_TABLE,
            community=community,
            port=port,
            timeout=timeout,
            retries=retries,
            allow_loopback=allow_loopback,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "model": None,
            "toner_mono": None,
            "toner_color": None,
            "cartridges": [],
            "waste": [],
            "trays": [],
            "paper_exact": False,
            "paper_capacity": None,
            "paper_remaining": None,
            "paper_percent": None,
            "queried_at": queried_at,
            "error": str(exc),
        }

    tray_oids: dict[str, Any] = {}
    colorant_oids: dict[str, Any] = {}
    descr_oids: dict[str, Any] = {}

    try:
        tray_oids = snmp_walk(
            target_ip,
            OID_INPUT_TRAY_TABLE,
            community=community,
            port=port,
            timeout=timeout,
            retries=retries,
            allow_loopback=allow_loopback,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Tray walk failed for %s: %s", target_ip, exc)

    try:
        colorant_oids = snmp_walk(
            target_ip,
            OID_MARKER_COLORANT_VALUE,
            community=community,
            port=port,
            timeout=timeout,
            retries=retries,
            allow_loopback=allow_loopback,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Colorant walk failed for %s: %s", target_ip, exc)

    try:
        descr_oids = snmp_get(
            target_ip,
            [OID_HR_DEVICE_DESCR, OID_SYS_DESCR],
            community=community,
            port=port,
            timeout=timeout,
            retries=retries,
            allow_loopback=allow_loopback,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Device description query failed for %s: %s", target_ip, exc)

    parsed = parse_printer_mib(
        supplies_oids=supplies_oids,
        tray_oids=tray_oids,
        colorant_oids=colorant_oids,
        sys_descr=descr_oids.get(OID_SYS_DESCR),
        hr_device_descr=descr_oids.get(OID_HR_DEVICE_DESCR),
    )
    parsed["queried_at"] = queried_at
    parsed["error"] = None if parsed["available"] else "Printer-MIB verisi bulunamadı"
    return parsed


# ---------------------------------------------------------------------------
# Windows Port -> IP Resolver
# ---------------------------------------------------------------------------


def is_local_or_virtual_port(port_name: str | None) -> bool:
    """Return True if a Windows printer port name is local (USB/LPT/COM) or virtual."""
    if not port_name:
        return False
    low = port_name.strip().lower()
    if not low:
        return False
    if low.startswith(_LOCAL_PORT_PREFIXES):
        return True
    return any(sub in low for sub in _LOCAL_PORT_SUBSTRINGS)


def _parse_env_printer_ips() -> dict[str, str]:
    raw = os.environ.get("ZEROPRINT_PRINTER_IPS", "").strip()
    if not raw:
        return {}
    mapping: dict[str, str] = {}
    if raw.startswith("{"):
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if (
                        isinstance(k, str)
                        and isinstance(v, str)
                        and k.strip()
                        and v.strip()
                    ):
                        mapping[k.strip()] = v.strip()
                return mapping
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to parse ZEROPRINT_PRINTER_IPS JSON: %s", exc)
    for part in raw.split(";"):
        if "=" in part:
            name, ip = part.split("=", 1)
            if name.strip() and ip.strip():
                mapping[name.strip()] = ip.strip()
    return mapping


def _extract_ip_from_port_string(port_name: str) -> str | None:
    match = _IPV4_EXTRACT_RE.search(port_name.strip())
    if not match:
        return None
    return match.group(1)


def _lookup_port_ip_in_registry(port_name: str) -> str | None:
    if winreg is None or not port_name:
        return None
    monitor_bases = (
        r"SYSTEM\CurrentControlSet\Control\Print\Monitors\Standard TCP/IP Port\Ports",
        r"SYSTEM\CurrentControlSet\Control\Print\Monitors\HP Standard TCP/IP Port\Ports",
        r"SYSTEM\CurrentControlSet\Control\Print\Monitors\LPR Port\Ports",
    )
    hklm = getattr(winreg, "HKEY_LOCAL_MACHINE", None)
    if hklm is None:
        return None

    for base in monitor_bases:
        subkey_path = f"{base}\\{port_name}"
        try:
            with winreg.OpenKey(hklm, subkey_path) as key:
                for value_name in ("IPAddress", "HostName"):
                    try:
                        val, _ = winreg.QueryValueEx(key, value_name)
                    except OSError:
                        continue
                    if isinstance(val, str) and val.strip():
                        candidate = val.strip()
                        try:
                            ipaddress.IPv4Address(candidate)
                            return candidate
                        except ValueError:
                            continue
        except OSError:
            continue
    return None


def resolve_printer_ip(
    printer_name: str,
    port_name: str | None = None,
    overrides: dict[str, Any] | None = None,
    *,
    allow_loopback: bool = False,
) -> str | None:
    """Resolve a printer's LAN IPv4 address using overrides, env, port parsing, and winreg."""
    name = (printer_name or "").strip()

    # 1. Manual overrides
    if overrides and name:
        override_entry = overrides.get(name)
        if isinstance(override_entry, dict):
            if override_entry.get("enabled", True) is False:
                return None
            raw_ip = str(override_entry.get("ip") or "").strip()
            if raw_ip:
                try:
                    return validate_snmp_host(raw_ip, allow_loopback=allow_loopback)
                except ValueError:
                    return None
        elif isinstance(override_entry, str) and override_entry.strip():
            try:
                return validate_snmp_host(
                    override_entry.strip(), allow_loopback=allow_loopback
                )
            except ValueError:
                return None

    # 2. ZEROPRINT_PRINTER_IPS environment mapping
    env_map = _parse_env_printer_ips()
    if name and name in env_map:
        try:
            return validate_snmp_host(env_map[name], allow_loopback=allow_loopback)
        except ValueError:
            return None

    # 3. Fast exit for local/virtual ports (zero registry or network calls)
    if is_local_or_virtual_port(port_name):
        return None

    if not port_name or not port_name.strip():
        return None

    clean_port = port_name.strip()

    # 4. Direct IP extraction from port string (IP_192.168.1.50, 192.168.1.50:9100, etc.)
    extracted = _extract_ip_from_port_string(clean_port)
    if extracted:
        try:
            return validate_snmp_host(extracted, allow_loopback=allow_loopback)
        except ValueError:
            pass

    # 5. Windows Registry lookup for named TCP/IP ports
    reg_ip = _lookup_port_ip_in_registry(clean_port)
    if reg_ip:
        try:
            return validate_snmp_host(reg_ip, allow_loopback=allow_loopback)
        except ValueError:
            return None

    return None


# ---------------------------------------------------------------------------
# Thread-safe SNMPSuppliesMonitor & Config Persistence
# ---------------------------------------------------------------------------


class SNMPSuppliesMonitor:
    """Thread-safe SNMP supplies monitor with TTL cache and JSON config overrides."""

    def __init__(
        self,
        config_path: str | Path | None = None,
        *,
        success_ttl: float = 25.0,
        failure_ttl: float = 60.0,
        timeout: float = 0.65,
        retries: int = 1,
        port: int = 161,
    ) -> None:
        self._lock = threading.RLock()
        self._config_path = Path(config_path) if config_path is not None else None
        self.success_ttl = float(success_ttl)
        self.failure_ttl = float(failure_ttl)
        self.timeout = float(timeout)
        self.retries = int(retries)
        self.port = int(port)
        # Cache key: (printer_name, ip, community, port) -> (expires_at, payload)
        self._cache: dict[tuple[str, str, str, int], tuple[float, dict[str, Any]]] = {}

    def _resolve_config_path(self) -> Path:
        if self._config_path is not None:
            return self._config_path
        env_path = os.environ.get("ZEROPRINT_SNMP_CONFIG_PATH", "").strip()
        if env_path:
            return Path(env_path)
        return _DEFAULT_CONFIG_PATH

    def _read_config_unlocked(self) -> dict[str, Any]:
        path = self._resolve_config_path()
        if not path.is_file():
            return {"printers": {}}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to read SNMP config %s: %s", path, exc)
            return {"printers": {}}
        if not isinstance(raw, dict):
            return {"printers": {}}
        printers_raw = raw.get("printers")
        if not isinstance(printers_raw, dict):
            return {"printers": {}}
        cleaned: dict[str, dict[str, Any]] = {}
        for name, entry in printers_raw.items():
            if isinstance(name, str) and name.strip() and isinstance(entry, dict):
                ip = str(entry.get("ip") or "").strip()
                if ip:
                    cleaned[name.strip()] = {
                        "ip": ip,
                        "community": str(entry.get("community") or "public").strip()
                        or "public",
                        "enabled": bool(entry.get("enabled", True)),
                    }
        return {"printers": cleaned}

    def _write_config_unlocked(self, config: dict[str, Any]) -> None:
        path = self._resolve_config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                delete=False,
                suffix=".tmp",
            ) as tmp_file:
                tmp_path = tmp_file.name
                json.dump(config, tmp_file, indent=2, ensure_ascii=False)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, path)
        except Exception:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise

    def get_config(self) -> dict[str, Any]:
        """Return current SNMP manual printer override configuration."""
        with self._lock:
            cfg = self._read_config_unlocked()
            return {"printers": {k: dict(v) for k, v in cfg["printers"].items()}}

    def set_printer_config(
        self,
        printer_name: str,
        ip: str,
        community: str = "public",
        enabled: bool = True,
        *,
        allow_loopback: bool = False,
    ) -> dict[str, Any]:
        """Save or update a manual SNMP IP/community override for a printer."""
        name = validate_printer_name(printer_name)
        validated_ip = validate_snmp_host(ip, allow_loopback=allow_loopback)
        clean_comm = validate_snmp_community(community)

        with self._lock:
            cfg = self._read_config_unlocked()
            cfg["printers"][name] = {
                "ip": validated_ip,
                "community": clean_comm,
                "enabled": bool(enabled),
            }
            self._write_config_unlocked(cfg)
            self.invalidate_cache(name)
            return {"printers": {k: dict(v) for k, v in cfg["printers"].items()}}

    def remove_printer_config(self, printer_name: str) -> dict[str, Any]:
        """Remove a manual SNMP override for `printer_name` if present."""
        name = (printer_name or "").strip()
        with self._lock:
            cfg = self._read_config_unlocked()
            if name in cfg["printers"]:
                del cfg["printers"][name]
                self._write_config_unlocked(cfg)
            self.invalidate_cache(name)
            return {"printers": {k: dict(v) for k, v in cfg["printers"].items()}}

    def invalidate_cache(self, printer_name: str | None = None) -> None:
        """Invalidate cached SNMP query results (for one printer or all)."""
        with self._lock:
            if printer_name is None:
                self._cache.clear()
            else:
                target = printer_name.strip()
                stale_keys = [k for k in self._cache if k[0] == target]
                for k in stale_keys:
                    del self._cache[k]

    def resolve_target(
        self,
        printer_name: str,
        port_name: str | None = None,
    ) -> tuple[str | None, str, bool]:
        """Resolve `(ip, community, enabled)` for a printer without performing network I/O."""
        name = (printer_name or "").strip()
        with self._lock:
            cfg = self._read_config_unlocked()
            overrides = cfg["printers"]
            entry = overrides.get(name)
            if isinstance(entry, dict):
                enabled = bool(entry.get("enabled", True))
                community = str(entry.get("community") or "public").strip() or "public"
                if not enabled:
                    return None, community, False
                ip = resolve_printer_ip(
                    name,
                    port_name=port_name,
                    overrides=overrides,
                    allow_loopback=False,
                )
                return ip, community, enabled

        ip = resolve_printer_ip(
            name,
            port_name=port_name,
            overrides=None,
            allow_loopback=False,
        )
        return ip, "public", True

    def get_printer_supplies(
        self,
        printer_name: str,
        port_name: str | None = None,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Query SNMP supplies for a printer using TTL cache; never raises on network failure."""
        name = (printer_name or "").strip()
        ip, community, enabled = self.resolve_target(name, port_name=port_name)

        if not enabled or not ip:
            return {
                "printer_name": name,
                "ip": ip,
                "available": False,
                "source": "software",
                "model": None,
                "paper_exact": False,
                "paper_capacity": None,
                "paper_remaining": None,
                "paper_percent": None,
                "toner_mono": None,
                "toner_color": None,
                "cartridges": [],
                "waste": [],
                "trays": [],
                "queried_at": None,
                "error": None if enabled else "SNMP devre dışı",
            }

        cache_key = (name, ip, community, self.port)
        now = time.monotonic()
        if not force_refresh:
            with self._lock:
                cached = self._cache.get(cache_key)
                if cached is not None and cached[0] > now:
                    return dict(cached[1])

        result = query_printer_snmp(
            ip,
            community=community,
            port=self.port,
            timeout=self.timeout,
            retries=self.retries,
            allow_loopback=True,
        )
        result["printer_name"] = name
        result["ip"] = ip
        result["source"] = "snmp" if result.get("available") else "software"

        ttl = self.success_ttl if result.get("available") else self.failure_ttl
        with self._lock:
            self._cache[cache_key] = (time.monotonic() + ttl, dict(result))

        return result


_snmp_monitor_lock = threading.Lock()
_snmp_monitor_instance: SNMPSuppliesMonitor | None = None


def get_snmp_monitor() -> SNMPSuppliesMonitor:
    """Return the process-wide SNMPSuppliesMonitor singleton."""
    global _snmp_monitor_instance
    if _snmp_monitor_instance is None:
        with _snmp_monitor_lock:
            if _snmp_monitor_instance is None:
                _snmp_monitor_instance = SNMPSuppliesMonitor()
    return _snmp_monitor_instance


def reset_snmp_monitor() -> SNMPSuppliesMonitor:
    """Reset the process-wide SNMPSuppliesMonitor singleton (for testing)."""
    global _snmp_monitor_instance
    with _snmp_monitor_lock:
        _snmp_monitor_instance = SNMPSuppliesMonitor()
        return _snmp_monitor_instance
