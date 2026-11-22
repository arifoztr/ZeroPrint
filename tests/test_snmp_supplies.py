"""Unit and integration tests for ZeroPrint RFC 3805 SNMP supplies telemetry."""

from __future__ import annotations

import socket
import threading
from pathlib import Path
from typing import Any, Self
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from core.snmp_supplies import (
    MAX_BER_DEPTH,
    MAX_PACKET_SIZE,
    SNMP_VERSION_1,
    SNMP_VERSION_2C,
    TAG_ENDOFMIBVIEW,
    TAG_GET_NEXT_REQUEST,
    TAG_GET_REQUEST,
    TAG_GET_RESPONSE,
    TAG_INTEGER,
    TAG_NULL,
    TAG_OCTET_STRING,
    TAG_OID,
    TAG_SEQUENCE,
    SNMPDecodeError,
    SNMPError,
    SNMPSuppliesMonitor,
    build_get_next_request,
    build_get_request,
    decode_oid,
    decode_tlv,
    encode_length,
    encode_oid,
    get_snmp_monitor,
    parse_printer_mib,
    parse_snmp_response,
    query_printer_snmp,
    reset_snmp_monitor,
    resolve_printer_ip,
    snmp_walk,
    validate_printer_name,
    validate_snmp_community,
    validate_snmp_host,
)
from server.app import create_app
from server.state import AppState, reset_state, set_state
from spooler.win_spooler import PrinterInfo, WindowsSpooler

# ---------------------------------------------------------------------------
# Helpers: Minimal Test SNMP Agent (Real UDP Socket)
# ---------------------------------------------------------------------------


def _tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + encode_length(len(value)) + value


def _enc_int(val: int) -> bytes:
    if val == 0:
        return _tlv(TAG_INTEGER, b"\x00")
    length = (val.bit_length() + 8) // 8
    raw = val.to_bytes(length, "big", signed=True)
    while len(raw) > 1 and (
        (raw[0] == 0x00 and (raw[1] & 0x80) == 0)
        or (raw[0] == 0xFF and (raw[1] & 0x80) != 0)
    ):
        raw = raw[1:]
    return _tlv(TAG_INTEGER, raw)


def _encode_value(val: Any) -> bytes:
    if val is None:
        return _tlv(TAG_NULL, b"")
    if isinstance(val, int):
        return _enc_int(val)
    return _tlv(TAG_OCTET_STRING, str(val).encode("utf-8"))


def _build_response_packet(
    version: int,
    community: str,
    request_id: int,
    varbinds: list[tuple[str, bytes]],
    error_status: int = 0,
    error_index: int = 0,
) -> bytes:
    vb_bytes = bytearray()
    for oid, val_tlv in varbinds:
        vb_bytes.extend(_tlv(TAG_SEQUENCE, _tlv(TAG_OID, encode_oid(oid)) + val_tlv))
    pdu = _tlv(
        TAG_GET_RESPONSE,
        _enc_int(request_id)
        + _enc_int(error_status)
        + _enc_int(error_index)
        + _tlv(TAG_SEQUENCE, bytes(vb_bytes)),
    )
    return _tlv(
        TAG_SEQUENCE,
        _enc_int(version) + _tlv(TAG_OCTET_STRING, community.encode("utf-8")) + pdu,
    )


def _oid_key(oid: str) -> tuple[int, ...]:
    return tuple(int(p) for p in oid.strip(".").split("."))


class _MockSNMPAgent:
    """In-process UDP mock SNMPv1/v2c server running on 127.0.0.1:0."""

    def __init__(
        self,
        mib: dict[str, Any],
        *,
        supported_versions: set[int] | None = None,
        drop_all: bool = False,
        loop_oid: str | None = None,
        mismatch_first_req_id: bool = False,
    ) -> None:
        self.mib = dict(mib)
        self.sorted_oids = sorted(self.mib.keys(), key=_oid_key)
        self.supported_versions = supported_versions or {
            SNMP_VERSION_1,
            SNMP_VERSION_2C,
        }
        self.drop_all = drop_all
        self.loop_oid = loop_oid
        self.mismatch_first_req_id = mismatch_first_req_id
        self.requests_received: list[tuple[int, int, str]] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.settimeout(0.05)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)
        self._sock.close()

    def _decode_request(self, pkt: bytes) -> tuple[int, str, int, int, list[str]]:
        _, outer, _ = decode_tlv(pkt, 0, 0)
        # version
        _, ver_b, off = decode_tlv(outer, 0, 1)
        version = int.from_bytes(ver_b, "big", signed=True)
        # community
        _, comm_b, off = decode_tlv(outer, off, 1)
        community = comm_b.decode("utf-8", errors="replace")
        # PDU
        pdu_tag, pdu_b, _ = decode_tlv(outer, off, 1)
        _, req_b, poff = decode_tlv(pdu_b, 0, 2)
        req_id = int.from_bytes(req_b, "big", signed=True)
        _, _err_s, poff = decode_tlv(pdu_b, poff, 2)
        _, _err_i, poff = decode_tlv(pdu_b, poff, 2)
        _, vbl_b, _ = decode_tlv(pdu_b, poff, 2)
        oids: list[str] = []
        voff = 0
        while voff < len(vbl_b):
            _, vb_b, voff = decode_tlv(vbl_b, voff, 3)
            _, oid_b, _ = decode_tlv(vb_b, 0, 4)
            oids.append(decode_oid(oid_b))
        return version, community, pdu_tag, req_id, oids

    def _serve(self) -> None:
        sent_mismatch = False
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(MAX_PACKET_SIZE)
            except TimeoutError:
                continue
            except OSError:
                break

            try:
                version, community, pdu_tag, req_id, oids = self._decode_request(data)
            except (SNMPDecodeError, ValueError):
                version = -1
            if version < 0:
                continue

            self.requests_received.append((version, pdu_tag, oids[0] if oids else ""))

            if self.drop_all:
                continue

            if version not in self.supported_versions:
                continue

            if self.mismatch_first_req_id and not sent_mismatch:
                sent_mismatch = True
                bogus = _build_response_packet(
                    version,
                    community,
                    req_id + 9999,
                    [(oids[0], _encode_value("bogus"))],
                )
                self._sock.sendto(bogus, addr)

            if pdu_tag == TAG_GET_REQUEST:
                resp_vbs: list[tuple[str, bytes]] = []
                for oid in oids:
                    if oid in self.mib:
                        resp_vbs.append((oid, _encode_value(self.mib[oid])))
                    elif version == SNMP_VERSION_2C:
                        resp_vbs.append((oid, _tlv(0x80, b"")))  # noSuchObject
                    else:
                        resp = _build_response_packet(
                            version,
                            community,
                            req_id,
                            [(oid, _tlv(TAG_NULL, b""))],
                            error_status=2,
                            error_index=1,
                        )
                        self._sock.sendto(resp, addr)
                        resp_vbs = []
                        break
                if resp_vbs:
                    self._sock.sendto(
                        _build_response_packet(version, community, req_id, resp_vbs),
                        addr,
                    )
            elif pdu_tag == TAG_GET_NEXT_REQUEST:
                req_oid = oids[0]
                if self.loop_oid is not None:
                    pkt = _build_response_packet(
                        version,
                        community,
                        req_id,
                        [(self.loop_oid, _encode_value(123))],
                    )
                    self._sock.sendto(pkt, addr)
                    continue

                req_t = _oid_key(req_oid)
                nxt = next((o for o in self.sorted_oids if _oid_key(o) > req_t), None)
                if nxt is not None:
                    pkt = _build_response_packet(
                        version,
                        community,
                        req_id,
                        [(nxt, _encode_value(self.mib[nxt]))],
                    )
                elif version == SNMP_VERSION_2C:
                    pkt = _build_response_packet(
                        version,
                        community,
                        req_id,
                        [(req_oid, _tlv(TAG_ENDOFMIBVIEW, b""))],
                    )
                else:
                    pkt = _build_response_packet(
                        version,
                        community,
                        req_id,
                        [(req_oid, _tlv(TAG_NULL, b""))],
                        error_status=2,
                        error_index=1,
                    )
                self._sock.sendto(pkt, addr)


def _color_copier_mib(
    *,
    paper_level: int = 320,
    paper_max: int = 500,
    yellow_level: int = 15,
    black_level: int = 80,
) -> dict[str, Any]:
    return {
        "1.3.6.1.2.1.1.1.0": "Canon iR-ADV C3520i",
        "1.3.6.1.2.1.25.3.2.1.3.1": "Canon iR-ADV C3520i",
        # Cartridge 1: Black (80%)
        "1.3.6.1.2.1.43.11.1.1.4.1.1": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.1": 3,
        "1.3.6.1.2.1.43.11.1.1.6.1.1": "Black Toner C-EXV49",
        "1.3.6.1.2.1.43.11.1.1.8.1.1": 100,
        "1.3.6.1.2.1.43.11.1.1.9.1.1": black_level,
        # Cartridge 2: Cyan (45%)
        "1.3.6.1.2.1.43.11.1.1.4.1.2": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.2": 3,
        "1.3.6.1.2.1.43.11.1.1.6.1.2": "Cyan Toner C-EXV49",
        "1.3.6.1.2.1.43.11.1.1.8.1.2": 100,
        "1.3.6.1.2.1.43.11.1.1.9.1.2": 45,
        # Cartridge 3: Magenta (60%)
        "1.3.6.1.2.1.43.11.1.1.4.1.3": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.3": 3,
        "1.3.6.1.2.1.43.11.1.1.6.1.3": "Magenta Toner C-EXV49",
        "1.3.6.1.2.1.43.11.1.1.8.1.3": 100,
        "1.3.6.1.2.1.43.11.1.1.9.1.3": 60,
        # Cartridge 4: Yellow (15% bottleneck)
        "1.3.6.1.2.1.43.11.1.1.4.1.4": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.4": 3,
        "1.3.6.1.2.1.43.11.1.1.6.1.4": "Yellow Toner C-EXV49",
        "1.3.6.1.2.1.43.11.1.1.8.1.4": 100,
        "1.3.6.1.2.1.43.11.1.1.9.1.4": yellow_level,
        # Waste Toner Box (Class == 4 -> MUST be excluded from toner%)
        "1.3.6.1.2.1.43.11.1.1.4.1.5": 4,
        "1.3.6.1.2.1.43.11.1.1.5.1.5": 4,
        "1.3.6.1.2.1.43.11.1.1.6.1.5": "Waste Toner Box WT-202",
        "1.3.6.1.2.1.43.11.1.1.8.1.5": 100,
        "1.3.6.1.2.1.43.11.1.1.9.1.5": 90,
        # Drum Unit (Type == 9 -> MUST be excluded)
        "1.3.6.1.2.1.43.11.1.1.4.1.6": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.6": 9,
        "1.3.6.1.2.1.43.11.1.1.6.1.6": "Black Drum Unit",
        "1.3.6.1.2.1.43.11.1.1.8.1.6": 100,
        "1.3.6.1.2.1.43.11.1.1.9.1.6": 5,
        # Tray 1
        "1.3.6.1.2.1.43.8.2.1.9.1.1": paper_max,
        "1.3.6.1.2.1.43.8.2.1.10.1.1": paper_level,
        "1.3.6.1.2.1.43.8.2.1.12.1.1": "iso_a4_210x297mm",
        "1.3.6.1.2.1.43.8.2.1.13.1.1": "Kaset 1 (A4)",
    }


# ---------------------------------------------------------------------------
# 1. ASN.1 BER Codec & Malformed Packet Security Tests
# ---------------------------------------------------------------------------


def test_ber_oid_and_length_roundtrip() -> None:
    for oid in ("1.3.6.1.2.1.43.11.1.1", "2.999.3.4", "0.0", "1.3.6.1.4.1.2699"):
        encoded = encode_oid(oid)
        assert decode_oid(encoded) == oid

    for length in (0, 1, 127, 128, 255, 65535):
        enc_len = encode_length(length)
        tlv = b"\x04" + enc_len + (b"x" * length)
        if length <= MAX_PACKET_SIZE - len(enc_len) - 1:
            tag, val, next_off = decode_tlv(tlv)
            assert tag == 0x04
            assert len(val) == length
            assert next_off == len(tlv)


def test_ber_packet_build_and_parse_roundtrip() -> None:
    req = build_get_request("1.3.6.1.2.1.1.1.0", community="public", request_id=42)
    assert req[0] == TAG_SEQUENCE
    next_req = build_get_next_request(
        "1.3.6.1.2.1.43.11.1.1",
        community="private",
        request_id=77,
        version=SNMP_VERSION_1,
    )
    assert next_req[0] == TAG_SEQUENCE

    resp_pkt = _build_response_packet(
        SNMP_VERSION_2C,
        "public",
        42,
        [("1.3.6.1.2.1.1.1.0", _encode_value("HP LaserJet Pro"))],
    )
    parsed = parse_snmp_response(resp_pkt, expected_request_id=42)
    assert parsed.version == SNMP_VERSION_2C
    assert parsed.request_id == 42
    assert parsed.varbinds[0].oid == "1.3.6.1.2.1.1.1.0"
    assert parsed.varbinds[0].value == "HP LaserJet Pro"


def test_ber_malformed_packet_security_guards() -> None:
    # 1. Oversized packet (> 65535 bytes)
    with pytest.raises(SNMPDecodeError):
        decode_tlv(b"\x04\x00" + b"a" * (MAX_PACKET_SIZE + 1))

    # 2. Truncated TLV / empty
    with pytest.raises(SNMPDecodeError):
        decode_tlv(b"")
    with pytest.raises(SNMPDecodeError):
        decode_tlv(b"\x30")
    with pytest.raises(SNMPDecodeError):
        decode_tlv(b"\x04\x10abc")

    # 3. Indefinite BER length (0x80)
    with pytest.raises(SNMPDecodeError):
        decode_tlv(b"\x30\x80\x02\x01\x00\x00\x00")

    # 4. Giant length field (> 4 length octets or overflowing length)
    with pytest.raises(SNMPDecodeError):
        decode_tlv(b"\x04\x85\x00\x00\x00\x00\x01a")
    with pytest.raises(SNMPDecodeError):
        decode_tlv(b"\x04\x84\x7f\xff\xff\xffabc")

    # 5. Deep ASN.1 nesting (> MAX_BER_DEPTH = 16)
    nested = b"\x02\x01\x01"
    for _ in range(MAX_BER_DEPTH + 3):
        nested = _tlv(TAG_SEQUENCE, nested)
    with pytest.raises(SNMPDecodeError):
        decode_tlv(nested)

    # 6. Malformed OID payloads (empty, truncated VLQ, non-minimal 0x80, overflow)
    for bad_oid in (b"", b"\x2b\x81", b"\x80\x01", b"\xff" * 10):
        with pytest.raises(SNMPDecodeError):
            decode_oid(bad_oid)

    # 7. Request ID mismatch
    resp_pkt = _build_response_packet(
        SNMP_VERSION_2C, "public", 100, [("1.3.6.1.2.1.1.1.0", _encode_value("ok"))]
    )
    with pytest.raises(SNMPDecodeError):
        parse_snmp_response(resp_pkt, expected_request_id=999)


# ---------------------------------------------------------------------------
# 2. Real UDP Socket End-to-End SNMP Client Tests
# ---------------------------------------------------------------------------


def test_snmp_walk_and_query_over_real_udp_socket_v2c_and_v1_fallback() -> None:
    mib = _color_copier_mib()

    # v2c happy path + mismatched request_id packet ignored
    with _MockSNMPAgent(mib, mismatch_first_req_id=True) as agent:
        result = query_printer_snmp(
            "127.0.0.1",
            port=agent.port,
            timeout=0.5,
            retries=1,
            allow_loopback=True,
        )
        assert result["available"] is True
        assert result["model"] == "Canon iR-ADV C3520i"
        assert result["toner_mono"]["percent"] == 80.0
        assert result["toner_color"]["percent"] == 15.0
        assert result["paper_exact"] is True
        assert result["paper_remaining"] == 320
        assert result["paper_capacity"] == 500
        assert result["paper_percent"] == 64.0

    # v2c dropped -> automatic SNMPv1 fallback
    with _MockSNMPAgent(mib, supported_versions={SNMP_VERSION_1}) as v1_agent:
        walked = snmp_walk(
            "127.0.0.1",
            "1.3.6.1.2.1.43.11.1.1",
            port=v1_agent.port,
            timeout=0.12,
            retries=0,
            allow_loopback=True,
        )
        assert "1.3.6.1.2.1.43.11.1.1.9.1.1" in walked
        assert walked["1.3.6.1.2.1.43.11.1.1.9.1.1"] == 80
        versions_seen = {v for v, _, _ in v1_agent.requests_received}
        assert versions_seen == {SNMP_VERSION_2C, SNMP_VERSION_1}


def test_snmp_walk_timeout_and_oid_loop_protection() -> None:
    # Timeout returns clean SNMPError in snmp_walk and graceful fallback in query_printer_snmp
    with _MockSNMPAgent({}, drop_all=True) as dead_agent:
        with pytest.raises(SNMPError):
            snmp_walk(
                "127.0.0.1",
                "1.3.6.1.2.1.43.11.1.1",
                port=dead_agent.port,
                timeout=0.08,
                retries=0,
                allow_loopback=True,
            )
        res = query_printer_snmp(
            "127.0.0.1",
            port=dead_agent.port,
            timeout=0.08,
            retries=0,
            allow_loopback=True,
        )
        assert res["available"] is False
        assert res["error"]

    # OID loop protection: agent keeps returning the same/smaller OID
    with _MockSNMPAgent({}, loop_oid="1.3.6.1.2.1.43.11.1.1") as loop_agent:
        walked = snmp_walk(
            "127.0.0.1",
            "1.3.6.1.2.1.43.11.1.1",
            port=loop_agent.port,
            timeout=0.2,
            retries=0,
            allow_loopback=True,
        )
        assert walked == {}


# ---------------------------------------------------------------------------
# 3. RFC 3805 Printer-MIB Parser Tests
# ---------------------------------------------------------------------------


def test_parse_printer_mib_filters_waste_drum_and_computes_color_bottleneck() -> None:
    mib = _color_copier_mib(yellow_level=12, black_level=75)
    parsed = parse_printer_mib(
        supplies_oids={k: v for k, v in mib.items() if ".43.11.1.1." in k},
        tray_oids={k: v for k, v in mib.items() if ".43.8.2.1." in k},
        hr_device_descr=mib["1.3.6.1.2.1.25.3.2.1.3.1"],
    )
    assert parsed["available"] is True
    assert parsed["toner_mono"]["percent"] == 75.0
    assert parsed["toner_color"]["percent"] == 12.0  # Yellow bottleneck
    assert len(parsed["cartridges"]) == 4
    assert all(
        c["color"] in ("black", "cyan", "magenta", "yellow")
        for c in parsed["cartridges"]
    )
    assert len(parsed["waste"]) == 1
    assert parsed["waste"][0]["name"] == "Waste Toner Box WT-202"


def test_parse_printer_mib_special_negative_values_and_tray_states() -> None:
    supplies = {
        # Black toner with -3 (ok_unknown -> MUST NOT be treated as 0%)
        "1.3.6.1.2.1.43.11.1.1.4.1.1": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.1": 3,
        "1.3.6.1.2.1.43.11.1.1.6.1.1": "Black Toner",
        "1.3.6.1.2.1.43.11.1.1.8.1.1": -2,
        "1.3.6.1.2.1.43.11.1.1.9.1.1": -3,
        # Cyan toner with -2 (unknown)
        "1.3.6.1.2.1.43.11.1.1.4.1.2": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.2": 3,
        "1.3.6.1.2.1.43.11.1.1.6.1.2": "Cyan Toner",
        "1.3.6.1.2.1.43.11.1.1.8.1.2": 100,
        "1.3.6.1.2.1.43.11.1.1.9.1.2": -2,
    }
    trays_sensor_only = {
        "1.3.6.1.2.1.43.8.2.1.9.1.1": 250,
        "1.3.6.1.2.1.43.8.2.1.10.1.1": -3,
        "1.3.6.1.2.1.43.8.2.1.13.1.1": "Tepsi 1",
    }
    parsed = parse_printer_mib(supplies_oids=supplies, tray_oids=trays_sensor_only)
    assert parsed["toner_mono"] is None
    assert parsed["toner_color"] is None
    assert parsed["cartridges"][0]["state"] == "ok_unknown"
    assert parsed["cartridges"][0]["percent"] is None
    assert parsed["cartridges"][1]["state"] == "unknown"
    assert parsed["cartridges"][1]["percent"] is None
    assert parsed["paper_exact"] is False
    assert parsed["trays"][0]["state"] == "has_paper"

    # Empty tray (level == 0) + exact tray (320/500)
    trays_mixed = {
        "1.3.6.1.2.1.43.8.2.1.9.1.1": 500,
        "1.3.6.1.2.1.43.8.2.1.10.1.1": 320,
        "1.3.6.1.2.1.43.8.2.1.13.1.1": "Kaset 1",
        "1.3.6.1.2.1.43.8.2.1.9.1.2": 250,
        "1.3.6.1.2.1.43.8.2.1.10.1.2": 0,
        "1.3.6.1.2.1.43.8.2.1.13.1.2": "Kaset 2",
    }
    parsed_exact = parse_printer_mib(tray_oids=trays_mixed)
    assert parsed_exact["paper_exact"] is True
    assert parsed_exact["paper_remaining"] == 320
    assert parsed_exact["paper_capacity"] == 750
    assert parsed_exact["trays"][1]["state"] == "empty"
    assert parsed_exact["trays"][1]["percent"] == 0.0


# ---------------------------------------------------------------------------
# 4. Port -> IP Resolution & IP Security Validation Tests
# ---------------------------------------------------------------------------


def test_validate_snmp_host_security_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ZEROPRINT_SNMP_ALLOW_LOOPBACK", raising=False)
    assert validate_snmp_host("192.168.1.50") == "192.168.1.50"
    assert validate_snmp_host("10.0.0.15") == "10.0.0.15"
    assert validate_snmp_host("172.16.4.20") == "172.16.4.20"
    assert validate_snmp_host("169.254.10.20") == "169.254.10.20"

    for forbidden in (
        "",
        "0.0.0.0",
        "224.0.0.1",
        "255.255.255.255",
        "8.8.8.8",
        "1.1.1.1",
        "127.0.0.1",
        "192.0.2.1",
        "198.51.100.42",
        "203.0.113.99",
        "100.64.0.1",
        "::1",
        "printer.local",
    ):
        with pytest.raises(ValueError):
            validate_snmp_host(forbidden)

    assert validate_snmp_host("127.0.0.1", allow_loopback=True) == "127.0.0.1"
    monkeypatch.setenv("ZEROPRINT_SNMP_ALLOW_LOOPBACK", "1")
    assert validate_snmp_host("127.0.0.1") == "127.0.0.1"


def test_resolve_printer_ip_formats_local_ports_env_and_winreg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZEROPRINT_PRINTER_IPS", raising=False)
    monkeypatch.delenv("ZEROPRINT_SNMP_ALLOW_LOOPBACK", raising=False)

    assert resolve_printer_ip("Canon", "IP_192.168.1.50") == "192.168.1.50"
    assert resolve_printer_ip("Canon", "IP_192.168.1.50_1") == "192.168.1.50"
    assert resolve_printer_ip("Canon", "192.168.1.50:9100") == "192.168.1.50"
    assert resolve_printer_ip("Canon", "http://192.168.1.50/ipp") == "192.168.1.50"
    assert resolve_printer_ip("Canon", r"\\192.168.1.50\print") == "192.168.1.50"

    # Local/virtual ports return None immediately without registry calls
    with patch("core.snmp_supplies.winreg") as mock_winreg:
        for local_port in (
            "USB001",
            "LPT1:",
            "COM2:",
            "FILE:",
            "PORTPROMPT:",
            "nul:",
            "SHRFAX:",
        ):
            assert resolve_printer_ip("LocalPrinter", local_port) is None
        mock_winreg.OpenKey.assert_not_called()

    # Env mapping priority
    monkeypatch.setenv(
        "ZEROPRINT_PRINTER_IPS", "Office Printer=10.0.0.55;Other=192.168.2.2"
    )
    assert resolve_printer_ip("Office Printer", "USB001") == "10.0.0.55"

    # Manual override beats env
    overrides = {"Office Printer": {"ip": "192.168.5.77", "enabled": True}}
    assert (
        resolve_printer_ip("Office Printer", "USB001", overrides=overrides)
        == "192.168.5.77"
    )
    assert (
        resolve_printer_ip(
            "Office Printer",
            "USB001",
            overrides={"Office Printer": {"ip": "192.168.5.77", "enabled": False}},
        )
        is None
    )

    # winreg lookup for named TCP/IP port
    mock_key = MagicMock()
    mock_key.__enter__.return_value = mock_key
    with patch("core.snmp_supplies.winreg") as mock_winreg:
        mock_winreg.HKEY_LOCAL_MACHINE = 0x80000002
        mock_winreg.OpenKey.return_value = mock_key
        mock_winreg.QueryValueEx.return_value = ("192.168.10.25", 1)
        assert resolve_printer_ip("NamedPortPrinter", "CanonPort") == "192.168.10.25"


# ---------------------------------------------------------------------------
# 5. Spooler port_name & get_printer_port Tests
# ---------------------------------------------------------------------------


@patch("spooler.win_spooler.win32print")
def test_spooler_extracts_port_name_and_get_printer_port_safe(
    mock_win32print: MagicMock,
) -> None:
    mock_win32print.PRINTER_ENUM_LOCAL = 2
    mock_win32print.PRINTER_ENUM_CONNECTIONS = 4
    mock_win32print.GetDefaultPrinter.return_value = "Canon_LAN"
    mock_win32print.EnumPrinters.return_value = [
        {"pPrinterName": "Canon_LAN", "Status": 0, "pPortName": "IP_192.168.1.88"},
        {"pPrinterName": "HP_USB", "Status": 0, "pPortName": "USB001"},
    ]
    mock_win32print.OpenPrinter.side_effect = lambda name: f"h_{name}"
    mock_win32print.GetPrinter.side_effect = lambda h, lvl: (
        {"Status": 0, "pPortName": "IP_192.168.1.88"}
        if "Canon_LAN" in h
        else {"Status": 0, "pPortName": "USB001"}
    )

    spooler = WindowsSpooler()
    printers = spooler.list_printers()
    assert printers[0].port_name == "IP_192.168.1.88"
    assert printers[1].port_name == "USB001"
    assert spooler.get_printer_port("Canon_LAN") == "IP_192.168.1.88"

    mock_win32print.OpenPrinter.side_effect = RuntimeError("spooler failure")
    assert spooler.get_printer_port("Canon_LAN") is None


# ---------------------------------------------------------------------------
# 6. Monitor TTL Cache + FastAPI Integration Tests
# ---------------------------------------------------------------------------


def _setup_test_app(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    printers: list[PrinterInfo],
    mock_port: int = 161,
) -> tuple[TestClient, AppState, SNMPSuppliesMonitor]:
    monkeypatch.setenv("ZEROPRINT_SNMP_ALLOW_LOOPBACK", "1")
    monkeypatch.setenv("ZEROPRINT_SNMP_CONFIG_PATH", str(tmp_path / "snmp_config.json"))
    reset_state()
    monitor = reset_snmp_monitor()
    monitor.port = mock_port

    class _FakeSpooler:
        def list_printers(self) -> list[PrinterInfo]:
            return list(printers)

        def get_printer_port(self, name: str) -> str | None:
            for p in printers:
                if p.name == name:
                    return p.port_name
            return None

    state = AppState(spooler=_FakeSpooler())  # type: ignore[arg-type]
    set_state(state)
    app = create_app()
    return TestClient(app), state, monitor


def test_api_kiosk_supplies_live_snmp_hybrid_usb_fallback_and_refresh(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    mib_full = _color_copier_mib(paper_level=320, paper_max=500, yellow_level=8)
    with _MockSNMPAgent(mib_full) as agent:
        printers = [
            PrinterInfo(
                name="Canon C3520",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=True,
                port_name="IP_127.0.0.1",
            ),
            PrinterInfo(
                name="HP USB",
                is_default=False,
                status=0,
                is_ready=True,
                supports_color=False,
                port_name="USB001",
            ),
        ]
        client, _state, _monitor = _setup_test_app(
            monkeypatch, tmp_path, printers, mock_port=agent.port
        )

        # 1. Full SNMP response from default network printer
        res = client.get("/api/kiosk/supplies")
        assert res.status_code == 200
        data = res.json()
        assert data["telemetry_source"] == "snmp"
        assert data["paper"]["source"] == "snmp"
        assert data["paper"]["remaining"] == 320
        assert data["paper"]["capacity"] == 500
        assert data["toner_mono"]["source"] == "snmp"
        assert data["toner_mono"]["percent"] == 80.0
        assert data["toner_color"]["source"] == "snmp"
        assert data["toner_color"]["percent"] == 8.0
        assert data["toner_color"]["status"] == "warning"
        assert any(a["code"] == "toner_color_low" for a in data["alerts"])
        assert len(data["printers_health"]) == 2
        assert data["printers_health"][0]["snmp"]["available"] is True
        assert data["printers_health"][1]["ip"] is None
        assert data["printers_health"][1]["snmp"]["source"] == "software"

        # 2. Explicit ?printer=HP USB falls back to software
        res_usb = client.get("/api/kiosk/supplies", params={"printer": "HP USB"})
        assert res_usb.status_code == 200
        usb_data = res_usb.json()
        assert usb_data["telemetry_source"] == "software"
        assert usb_data["paper"]["source"] == "software"

        # 3. Cache hit vs ?refresh=true
        req_count_before = len(agent.requests_received)
        client.get("/api/kiosk/supplies")
        assert len(agent.requests_received) == req_count_before
        client.get("/api/kiosk/supplies", params={"refresh": "true"})
        assert len(agent.requests_received) > req_count_before

    # 4. Hybrid mode: paper sensor returns -3 (has_paper), toner exact via SNMP
    hybrid_mib = {
        "1.3.6.1.2.1.25.3.2.1.3.1": "Kyocera M2040dn",
        "1.3.6.1.2.1.43.11.1.1.4.1.1": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.1": 3,
        "1.3.6.1.2.1.43.11.1.1.6.1.1": "Black Toner TK-1170",
        "1.3.6.1.2.1.43.11.1.1.8.1.1": 100,
        "1.3.6.1.2.1.43.11.1.1.9.1.1": 62,
        "1.3.6.1.2.1.43.8.2.1.9.1.1": 250,
        "1.3.6.1.2.1.43.8.2.1.10.1.1": -3,
        "1.3.6.1.2.1.43.8.2.1.13.1.1": "Tepsi 1",
    }
    with _MockSNMPAgent(hybrid_mib) as hybrid_agent:
        printers = [
            PrinterInfo(
                name="Kyocera M2040",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=False,
                port_name="IP_127.0.0.1",
            )
        ]
        client, _state, _ = _setup_test_app(
            monkeypatch, tmp_path, printers, mock_port=hybrid_agent.port
        )
        res_h = client.get("/api/kiosk/supplies")
        assert res_h.status_code == 200
        hdata = res_h.json()
        assert hdata["telemetry_source"] == "hybrid"
        assert hdata["toner_mono"]["source"] == "snmp"
        assert hdata["toner_mono"]["percent"] == 62.0
        assert hdata["paper"]["source"] == "software"
        assert hdata["paper"]["trays"][0]["state"] == "has_paper"
        assert hdata["toner_color"]["source"] == "software"


def test_api_snmp_config_crud_validation_and_non_loopback_acl(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    printers = [
        PrinterInfo(
            name="USB_Canon",
            is_default=True,
            status=0,
            is_ready=True,
            port_name="USB001",
        )
    ]
    client, _state, _monitor = _setup_test_app(monkeypatch, tmp_path, printers)
    monkeypatch.delenv("ZEROPRINT_SNMP_ALLOW_LOOPBACK", raising=False)

    # GET config
    res_get = client.get("/api/kiosk/supplies/snmp-config")
    assert res_get.status_code == 200
    assert res_get.json()["config"] == {"printers": {}}
    assert res_get.json()["printers"][0]["name"] == "USB_Canon"

    # Reject forbidden IPs (public, 0.0.0.0, multicast, loopback without env)
    for bad_ip in ("8.8.8.8", "0.0.0.0", "224.0.0.1", "127.0.0.1", "not-an-ip"):
        res_bad = client.post(
            "/api/kiosk/supplies/snmp-config",
            json={"printer_name": "USB_Canon", "ip": bad_ip},
        )
        assert res_bad.status_code == 400

    # Save valid LAN IP
    res_ok = client.post(
        "/api/kiosk/supplies/snmp-config",
        json={
            "printer_name": "USB_Canon",
            "ip": "192.168.1.50",
            "community": "public",
            "enabled": True,
        },
    )
    assert res_ok.status_code == 200
    cfg = res_ok.json()["config"]["printers"]["USB_Canon"]
    assert cfg["ip"] == "192.168.1.50"
    assert cfg["enabled"] is True

    # Delete override via ip=None
    res_del = client.post(
        "/api/kiosk/supplies/snmp-config",
        json={"printer_name": "USB_Canon", "ip": None},
    )
    assert res_del.status_code == 200
    assert "USB_Canon" not in res_del.json()["config"]["printers"]

    # Non-loopback LAN client must receive 403 on all kiosk supplies endpoints
    lan_client = TestClient(create_app(), client=("192.168.1.99", 54321))
    assert lan_client.get("/api/kiosk/supplies").status_code == 403
    assert lan_client.get("/api/kiosk/supplies/snmp-config").status_code == 403
    assert (
        lan_client.post(
            "/api/kiosk/supplies/snmp-config",
            json={"printer_name": "USB_Canon", "ip": "192.168.1.50"},
        ).status_code
        == 403
    )


def test_parse_printer_mib_uses_colorant_table_when_desc_omits_color() -> None:
    supplies = {
        "1.3.6.1.2.1.43.11.1.1.3.1.1": 1,
        "1.3.6.1.2.1.43.11.1.1.4.1.1": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.1": 15,
        "1.3.6.1.2.1.43.11.1.1.6.1.1": "TK-5240K",
        "1.3.6.1.2.1.43.11.1.1.8.1.1": 4000,
        "1.3.6.1.2.1.43.11.1.1.9.1.1": 2000,
        "1.3.6.1.2.1.43.11.1.1.3.1.2": 2,
        "1.3.6.1.2.1.43.11.1.1.4.1.2": 3,
        "1.3.6.1.2.1.43.11.1.1.5.1.2": 15,
        "1.3.6.1.2.1.43.11.1.1.6.1.2": "TK-5240C",
        "1.3.6.1.2.1.43.11.1.1.8.1.2": 3000,
        "1.3.6.1.2.1.43.11.1.1.9.1.2": 900,
    }
    colorants = {
        "1.3.6.1.2.1.43.12.1.1.4.1.1": "black",
        "1.3.6.1.2.1.43.12.1.1.4.1.2": "cyan",
    }
    parsed = parse_printer_mib(supplies_oids=supplies, colorant_oids=colorants)
    assert parsed["toner_mono"]["percent"] == 50.0
    assert parsed["toner_color"]["percent"] == 30.0
    assert parsed["cartridges"][0]["color"] == "black"
    assert parsed["cartridges"][1]["color"] == "cyan"


def test_monitor_failure_ttl_cache_and_singleton(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ZEROPRINT_SNMP_ALLOW_LOOPBACK", "1")
    monkeypatch.setenv("ZEROPRINT_SNMP_CONFIG_PATH", str(tmp_path / "cfg.json"))
    m1 = reset_snmp_monitor()
    m2 = get_snmp_monitor()
    assert m1 is m2

    with _MockSNMPAgent({}, drop_all=True) as dead:
        m1.port = dead.port
        m1.timeout = 0.05
        m1.retries = 0
        m1.set_printer_config("DeadPrinter", "127.0.0.1", allow_loopback=True)
        r1 = m1.get_printer_supplies("DeadPrinter")
        assert r1["available"] is False
        calls_after_first = len(dead.requests_received)
        assert calls_after_first >= 1

        # Cached failure must NOT send new UDP packets within failure_ttl
        r2 = m1.get_printer_supplies("DeadPrinter")
        assert r2["available"] is False
        assert len(dead.requests_received) == calls_after_first


def test_printer_name_and_community_validation_guards(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert validate_printer_name("  HP LaserJet Pro  ") == "HP LaserJet Pro"
    assert validate_snmp_community("  public  ") == "public"

    for bad_name in ("", "   ", "Printer\nEvil", "Printer\x00", "A" * 257):
        with pytest.raises(ValueError):
            validate_printer_name(bad_name)

    for bad_comm in ("", "   ", "pub\nlic", "pub\x00", "t\u00fcrk\u00e7e", "c" * 65):
        with pytest.raises(ValueError):
            validate_snmp_community(bad_comm)
        with pytest.raises(ValueError):
            build_get_request("1.3.6.1.2.1.1.1.0", community=bad_comm)

    client, _state, _monitor = _setup_test_app(monkeypatch, tmp_path, [])
    res_bad_comm = client.post(
        "/api/kiosk/supplies/snmp-config",
        json={"printer_name": "Canon", "ip": "192.168.1.50", "community": "bad\ncomm"},
    )
    assert res_bad_comm.status_code == 422

    res_bad_name = client.post(
        "/api/kiosk/supplies/snmp-config",
        json={"printer_name": "Canon\x00", "ip": "192.168.1.50"},
    )
    assert res_bad_name.status_code == 422


def test_snmp_toner_ten_percent_threshold_consistency(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Exactly 10.0% toner must remain "ok" and NOT emit low-toner alerts
    mib_10 = _color_copier_mib(black_level=10, yellow_level=10)
    with _MockSNMPAgent(mib_10) as agent:
        printers = [
            PrinterInfo(
                name="Canon C3520",
                is_default=True,
                status=0,
                is_ready=True,
                supports_color=True,
                port_name="IP_127.0.0.1",
            )
        ]
        client, _state, _monitor = _setup_test_app(
            monkeypatch, tmp_path, printers, mock_port=agent.port
        )
        res = client.get("/api/kiosk/supplies")
        assert res.status_code == 200
        data = res.json()
        assert data["toner_mono"]["percent"] == 10.0
        assert data["toner_mono"]["status"] == "ok"
        assert data["toner_color"]["percent"] == 10.0
        assert data["toner_color"]["status"] == "ok"
        codes = {a["code"] for a in data["alerts"]}
        assert "toner_mono_low" not in codes
        assert "toner_color_low" not in codes


def test_monitor_atomic_config_write_cleans_temp_on_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg_path = tmp_path / "snmp_config.json"
    monitor = SNMPSuppliesMonitor(config_path=cfg_path)
    monitor.set_printer_config("Initial", "192.168.1.10")
    original_content = cfg_path.read_text(encoding="utf-8")

    with (
        patch("core.snmp_supplies.os.replace", side_effect=OSError("disk error")),
        pytest.raises(OSError),
    ):
        monitor.set_printer_config("Second", "192.168.1.20")

    # Original file remains intact and no .tmp files linger
    assert cfg_path.read_text(encoding="utf-8") == original_content
    assert list(tmp_path.glob("*.tmp")) == []
