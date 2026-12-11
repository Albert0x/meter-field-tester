import pytest

from dlt645_tester.protocol.frame import hexs
from dlt645_tester.protocol.modbus.annotate import annotate_request, annotate_response
from dlt645_tester.protocol.modbus.codes import explain_exception
from dlt645_tester.protocol.modbus.decode import ModbusPoint, decode_point, describe_registers
from dlt645_tester.protocol.modbus.frame import (
    MbParseStatus, build_read, crc16, parse_request, parse_response, register_ref, with_crc,
)
from dlt645_tester.transport.base import FORMAT_8E1, FORMAT_8N1, SerialFormat


# --- 组帧 / CRC（公开资料中的标准示例帧） ---
def test_crc_known_frames():
    assert hexs(build_read(1, 0x03, 0, 1)) == "01 03 00 00 00 01 84 0A"
    assert hexs(build_read(1, 0x03, 0, 10)) == "01 03 00 00 00 0A C5 CD"
    assert crc16(b"") == 0xFFFF


@pytest.mark.parametrize("func", [0x01, 0x02, 0x05, 0x06, 0x0F, 0x10, 0x83])
def test_only_read_functions_allowed(func):
    with pytest.raises(ValueError):
        build_read(1, func, 0, 1)


@pytest.mark.parametrize("slave,start,count", [(0, 0, 1), (248, 0, 1), (1, 0, 0), (1, 0, 126),
                                               (1, 0xFFFF, 2), (1, -1, 1)])
def test_build_read_rejects_bad_args(slave, start, count):
    with pytest.raises(ValueError):
        build_read(slave, 0x03, start, count)


def test_parse_request_roundtrip():
    req = parse_request(build_read(5, 0x04, 0x1000, 4))
    assert (req.slave, req.func, req.start, req.count) == (5, 0x04, 0x1000, 4)
    assert parse_request(b"\x01\x03\x00\x00\x00\x01\x00\x00") is None


# --- 解帧 ---
NORMAL = with_crc(bytes.fromhex("010304435C199A"))   # 站号1 03H 4字节 = 220.1(float ABCD)


def test_parse_normal():
    r = parse_response(NORMAL, 0x03)
    assert r.status is MbParseStatus.OK and r.consumed == len(NORMAL) and r.skipped == 0
    assert r.frame.slave == 1 and r.frame.registers == bytes.fromhex("435C199A")


def test_parse_exception():
    raw = with_crc(bytes.fromhex("018302"))
    r = parse_response(raw, 0x03)
    assert r.status is MbParseStatus.OK
    assert r.frame.is_exception and r.frame.exception_code == 2 and r.frame.base_func == 3


def test_parse_incomplete_chunks():
    for n in range(1, len(NORMAL)):
        assert parse_response(NORMAL[:n], 0x03).status is MbParseStatus.INCOMPLETE


def test_parse_crc_error():
    bad = NORMAL[:-1] + bytes([NORMAL[-1] ^ 0xFF])
    r = parse_response(bad, 0x03)
    assert r.status is MbParseStatus.CRC_ERROR and "CRC" in r.detail


def test_parse_skips_leading_noise():
    r = parse_response(b"\x00\xFF" + NORMAL, 0x03)
    assert r.status is MbParseStatus.OK and r.skipped == 2 and r.frame.raw == NORMAL


def test_parse_wrong_function_is_no_frame():
    assert parse_response(NORMAL, 0x04).status is MbParseStatus.NO_FRAME


def test_parse_other_slave_still_parsed():
    raw = with_crc(bytes.fromhex("0703020001"))
    r = parse_response(raw, 0x03)
    assert r.status is MbParseStatus.OK and r.frame.slave == 7


# --- 解码 ---
@pytest.mark.parametrize("order,raw", [("ABCD", "435C199A"), ("CDAB", "199A435C"),
                                       ("BADC", "5C439A19"), ("DCBA", "9A195C43")])
def test_float_word_orders(order, raw):
    d = decode_point(ModbusPoint("Ua", 3, 0, "f32", order, 1, "V"), bytes.fromhex(raw))
    assert d.ok and d.text == "220.1 V"


def test_int_types_and_scale():
    p = ModbusPoint("Ia", 3, 0, "i16", scale=0.01, unit="A")
    assert decode_point(p, bytes.fromhex("FF38")).text == "-2 A"
    assert decode_point(ModbusPoint("E", 4, 0, "u32", "CDAB", 0.1, "kWh"),
                        bytes.fromhex("E240" "0001")).text == "12345.6 kWh"
    assert decode_point(ModbusPoint("x", 3, 0, "u16", "BADC"), bytes.fromhex("3412")).value == 0x1234


def test_decode_bad_float_and_length():
    assert not decode_point(ModbusPoint("x", 3, 0, "f32"), bytes.fromhex("7FC00000")).ok
    assert not decode_point(ModbusPoint("x", 3, 0, "f32"), bytes.fromhex("0000")).ok


def test_point_rejects_write_func_and_bad_types():
    with pytest.raises(ValueError):
        ModbusPoint("x", 6, 0)
    with pytest.raises(ValueError):
        ModbusPoint("x", 3, 0, "f64")
    with pytest.raises(ValueError):
        ModbusPoint("x", 3, 0xFFFF, "f32")


def test_describe_registers_and_refs():
    assert describe_registers(10, bytes.fromhex("00DC0001")) == "[10]=00DCH(220) [11]=0001H(1)"
    assert register_ref(3, 0) == "40001" and register_ref(4, 99) == "30100"
    assert register_ref(3, 9999) == "410000"


# --- 注释 ---
def test_annotate_request_and_response():
    segs = annotate_request(build_read(1, 3, 0, 2))
    assert [s.raw for s in segs][0] == b"\x01" and "40001" in segs[2].meaning and "✓" in segs[-1].meaning
    frame = parse_response(NORMAL, 0x03).frame
    texts = [s.meaning for s in annotate_response(frame, 1, 0)]
    assert "✓ 与请求一致" in texts[0] and any("435CH" in t for t in texts)
    exc = parse_response(with_crc(bytes.fromhex("018302")), 3).frame
    texts = [s.meaning for s in annotate_response(exc, 2, 0)]
    assert "与请求不符" in texts[0] and "非法数据地址" in texts[2]


def test_exception_text():
    assert "非法功能" in explain_exception(1) and "未定义" in explain_exception(0x7F)


# --- 串口格式 ---
def test_serial_format():
    assert str(FORMAT_8E1) == "8E1" and FORMAT_8E1.bits_per_char == 11
    assert FORMAT_8N1.bits_per_char == 10 and SerialFormat.parse(" 8n2 ") == SerialFormat(8, "N", 2)
    for bad in ("8X1", "9E1", "8E3", "8E"):
        with pytest.raises(ValueError):
            SerialFormat.parse(bad)


def test_float_display_precision_and_tiny_values():
    e = ModbusPoint("E", 3, 0, "f32", unit="kWh")
    import struct
    assert decode_point(e, struct.pack(">f", 12340.12)).text == "12340.12 kWh"
    wrong = decode_point(ModbusPoint("Ua", 3, 0, "f32", "CDAB"), bytes.fromhex("435C199A"))
    assert wrong.ok and wrong.text != "0" and "e-" in wrong.text   # 字序错时不能显示成 0


def test_interpret_rows():
    from dlt645_tester.protocol.modbus.decode import EXPLORE_COLUMNS, interpret
    rows = interpret(bytes.fromhex("435C199A" "FFFF"))
    assert len(rows) == 3 and all(len(r) == len(EXPLORE_COLUMNS) for r in rows)
    assert rows[0][0] == "17244" and rows[0][2] == "220.1"            # f32 ABCD
    assert interpret(bytes.fromhex("199A435C"))[0][3] == "220.1"       # 字交换（CDAB）的表
    assert rows[2][1] == "-1" and rows[2][2] == "—"                    # 最后一个寄存器没有 32 位解读
    assert interpret(bytes.fromhex("7FC00000"))[0][2] == "—"           # NaN 显示为 —
@pytest.mark.parametrize("scale", [float("nan"), float("inf"), float("-inf")])
def test_modbus_point_rejects_nonfinite_scale(scale):
    with pytest.raises(ValueError, match="倍率"):
        ModbusPoint("x", 3, 0, scale=scale)


def test_modbus_scaled_value_overflow_returns_decode_failure():
    decoded = decode_point(ModbusPoint("x", 3, 0, scale=1e308), bytes.fromhex("0002"))
    assert not decoded.ok and decoded.value is None and "超出数值范围" in decoded.text
