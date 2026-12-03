import pytest
from dlt645_tester.protocol.catalog import find_item, PROBE_1997
from dlt645_tester.protocol.decode import decode_value


def d(di, hexstr):
    return decode_value(find_item(di), bytes.fromhex(hexstr))


@pytest.mark.parametrize("di,payload,text,value", [
    (0x02010100, "0122", "220.1 V", 220.1),
    (0x02020100, "341280", "-1.234 A", -1.234),
    (0x02030000, "238100", "0.8123 kW", 0.8123),
    (0x02060000, "8709", "0.987", 0.987),
    (0x02060000, "0000", "0.000", 0.0),
    (0x02800002, "0150", "50.01 Hz", 50.01),
    (0x00000000, "67452301", "12345.67 kWh", 12345.67),
    (0x00000000, "34120080", "-12.34 kWh", -12.34),
    (0x00010000, "00000000", "0.00 kWh", 0.0),
    (0x04000402, "785634120000", "000012345678", "000012345678"),
    (0x04000101, "04031226", "2026-12-03 星期四", "2026-12-03 星期四"),
    (0x04000102, "210314", "14:03:21", "14:03:21"),
])
def test_decode(di, payload, text, value):
    r = d(di, payload)
    assert r.ok and r.text == text and r.value == value


def test_steps():
    assert d(0x02010100, "0122").steps == "倒序 → 2201，格式 XXX.X → 220.1 V"
    assert d(0x02020100, "341280").steps == "倒序 → 801234，最高位为符号位（负），格式 XXX.XXX → -1.234 A"


def test_ascii():
    r = decode_value(find_item(0x0400040B), (b"DTSD341" + b"\x00" * 3)[::-1])
    assert r.ok and r.text == "DTSD341"


def test_block():
    r = d(0x0201FF00, "012298211322")
    assert r.value == (220.1, 219.8, 221.3)
    assert r.text == "220.1 V / 219.8 V / 221.3 V"


def test_non_bcd():
    r = d(0x02010100, "AB22")
    assert not r.ok and r.value is None and r.text == "非 BCD 数据（AB 22）"


def test_length_mismatch():
    r = d(0x02010100, "01")
    assert not r.ok and r.text == "长度不符：应为 2 字节，收到 1 字节（01）"


def test_probe_1997():
    assert decode_value(PROBE_1997, bytes.fromhex("67452301")).text == "12345.67 kWh"
