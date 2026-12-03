import pytest
from dlt645_tester.protocol.frame import *

A = "000012345678"
RX = bytes.fromhex("FEFEFEFE68785634120000689106333434353455D416")


def test_build_read_2007_matches_spec_example():
    assert hexs(build_read_2007(A, 0x02010100)) == "FE FE FE FE 68 78 56 34 12 00 00 68 11 04 33 34 34 35 C9 16"


def test_build_read_address():
    assert hexs(build_read_address_2007()) == "FE FE FE FE 68 AA AA AA AA AA AA 68 13 00 DF 16"


def test_build_read_follow():
    assert hexs(build_read_follow_2007(A, 0x04000403, 1)) == "FE FE FE FE 68 78 56 34 12 00 00 68 12 05 36 37 33 37 34 06 16"


def test_build_read_1997():
    assert hexs(build_read_1997(A, 0x9010)) == "FE FE FE FE 68 78 56 34 12 00 00 68 01 02 43 C3 ED 16"
    assert hexs(build_read_1997(WILDCARD_ADDRESS, 0x9010)) == "FE FE FE FE 68 AA AA AA AA AA AA 68 01 02 43 C3 D5 16"


def test_build_frame_rejects_long_data():
    with pytest.raises(ValueError):
        build_frame(A, 0x11, bytes(201))


def test_normalize_address():
    assert normalize_address("12345678") == A
    assert normalize_address(" 0000 1234 5678 ") == A
    for bad in ["", "   ", "1234567890123", "12A4"]:
        with pytest.raises(ValueError):
            normalize_address(bad)


def test_address_roundtrip():
    assert encode_address(A) == bytes.fromhex("785634120000")
    assert decode_address(bytes.fromhex("785634120000")) == A


def test_parse_ok_with_preamble():
    r = parse_frame(RX)
    assert r.status is ParseStatus.OK
    assert r.frame.address == A and r.frame.control == 0x91
    assert r.frame.data == bytes.fromhex("000101020122")
    assert r.frame.preamble == PREAMBLE and r.consumed == len(RX)


def test_parse_ok_without_preamble():
    r = parse_frame(RX[4:])
    assert r.status is ParseStatus.OK and r.frame.preamble == b""


def test_parse_skips_noise():
    r = parse_frame(b"\x00\xFF" + RX)
    assert r.status is ParseStatus.OK
    assert r.leading == b"\x00\xFF" + PREAMBLE and r.frame.preamble == PREAMBLE


def test_parse_incomplete():
    for buf in [b"", b"\xFE\xFE", RX[:-3]]:
        assert parse_frame(buf).status is ParseStatus.INCOMPLETE


def test_parse_checksum_error():
    bad = RX[:-2] + b"\xD5\x16"
    r = parse_frame(bad)
    assert r.status is ParseStatus.CHECKSUM_ERROR
    assert r.detail == "校验和错误：计算 D4，收到 D5"


def test_parse_bad_structure():
    assert parse_frame(RX[:11] + b"\x00" + RX[12:]).status is ParseStatus.BAD_STRUCTURE
    assert parse_frame(RX[:-1] + b"\x17").status is ParseStatus.BAD_STRUCTURE


def test_parse_no_frame():
    r = parse_frame(b"\x12\x34\x56")
    assert r.status is ParseStatus.NO_FRAME and r.detail == "未找到帧起始符 68"


def test_build_frame_rejects_master_commands_other_than_reads():
    for control in (0x14, 0x15, 0x08, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x1B, 0x04):
        with pytest.raises(ValueError, match="只允许读命令"):
            build_frame(A, control, b"\x00")
    build_frame(A, 0x91, b"\x00")  # 从站方向（模拟电表应答）不受限制
