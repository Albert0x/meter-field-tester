import pytest
from dlt645_tester.protocol.codes import *
from dlt645_tester.protocol.catalog import *

V7, V9 = Version.V2007, Version.V1997


@pytest.mark.parametrize("c,v,text", [
    (0x11, V7, "主站请求 · 读数据"),
    (0x91, V7, "从站应答 · 正常 · 无后续帧 · 读数据"),
    (0xB1, V7, "从站应答 · 正常 · 有后续帧 · 读数据"),
    (0xD1, V7, "从站应答 · 异常 · 读数据"),
    (0x93, V7, "从站应答 · 正常 · 无后续帧 · 读通信地址"),
    (0x01, V9, "主站请求 · 1997 · 读数据"),
    (0x81, V9, "从站应答 · 正常 · 无后续帧 · 1997 · 读数据"),
    (0xC1, V9, "从站应答 · 异常 · 1997 · 读数据"),
])
def test_describe_control(c, v, text):
    assert describe_control(c, v) == text


def test_explain_err():
    assert explain_err(0x02) == [(1, "无请求数据")]
    assert explain_err(0x05) == [(0, "其他错误"), (2, "密码错/未授权")]
    assert explain_err(0x80) == [(7, "保留")]
    assert explain_err(0x00) == []


def test_check_items():
    assert len(CHECK_ITEMS) == 18
    assert len({i.di for i in CHECK_ITEMS}) == 18
    assert [i.group for i in CHECK_ITEMS[:4]] == ["表信息", "表信息", "表信息", "电压"]


def test_patterns_match_lengths():
    for item in CHECK_ITEMS + MANUAL_ITEMS + (PROBE_1997,):
        if item.pattern != "ASCII":
            assert sum(ch.isalpha() for ch in item.pattern) == item.length * 2, item.name


def test_find_and_format():
    assert find_item(0x02010100).name == "A相电压"
    assert find_item(0x9010, V9) is PROBE_1997
    assert find_item(0x12345678) is None
    assert format_di(0x02010100) == "02 01 01 00"
    assert format_di(0x9010, V9) == "90 10"


def test_parse_di_text():
    for ok in ["02 01 01 00", "02010100", "0x02010100", "0X02010100", " 02 01 01 00 "]:
        assert parse_di_text(ok) == 0x02010100
    assert parse_di_text("0400040b") == 0x0400040B
    for bad in ["", "020101", "0201010000", "02 01 01 0G"]:
        with pytest.raises(ValueError, match="数据标识应为 4 字节"):
            parse_di_text(bad)
