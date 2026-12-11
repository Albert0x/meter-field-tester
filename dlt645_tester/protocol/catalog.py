"""数据项目录（规格书附录 A，只收录现场验证常用项）。"""
from __future__ import annotations

from dataclasses import dataclass

from .codes import Version

__all__ = [
    "DataItem", "CHECK_ITEMS", "MANUAL_ITEMS", "ADDRESS_ITEM", "PROBE_1997",
    "find_item", "format_di", "parse_di_text",
]


@dataclass(frozen=True)
class DataItem:
    di: int
    name: str
    group: str
    pattern: str
    length: int            # 每个子项字节数
    unit: str = ""
    signed: bool = False
    version: Version = Version.V2007
    count: int = 1         # 数据块子项个数


def _item(di, name, group, pattern, length, unit="", signed=False, count=1):
    return DataItem(di, name, group, pattern, length, unit, signed, Version.V2007, count)


CHECK_ITEMS: tuple[DataItem, ...] = (
    _item(0x04000402, "表号", "表信息", "NNNNNNNNNNNN", 6),
    _item(0x04000101, "日期及星期", "表信息", "YYMMDDWW", 4),
    _item(0x04000102, "时间", "表信息", "hhmmss", 3),
    _item(0x02010100, "A相电压", "电压", "XXX.X", 2, "V"),
    _item(0x02010200, "B相电压", "电压", "XXX.X", 2, "V"),
    _item(0x02010300, "C相电压", "电压", "XXX.X", 2, "V"),
    _item(0x02020100, "A相电流", "电流", "XXX.XXX", 3, "A", True),
    _item(0x02020200, "B相电流", "电流", "XXX.XXX", 3, "A", True),
    _item(0x02020300, "C相电流", "电流", "XXX.XXX", 3, "A", True),
    _item(0x02030000, "瞬时总有功功率", "功率", "XX.XXXX", 3, "kW", True),
    _item(0x02030100, "瞬时A相有功功率", "功率", "XX.XXXX", 3, "kW", True),
    _item(0x02030200, "瞬时B相有功功率", "功率", "XX.XXXX", 3, "kW", True),
    _item(0x02030300, "瞬时C相有功功率", "功率", "XX.XXXX", 3, "kW", True),
    _item(0x02060000, "总功率因数", "功率", "X.XXX", 2, "", True),
    _item(0x02800002, "电网频率", "功率", "XX.XX", 2, "Hz"),
    _item(0x00000000, "(当前)组合有功总电能", "电能", "XXXXXX.XX", 4, "kWh", True),
    _item(0x00010000, "(当前)正向有功总电能", "电能", "XXXXXX.XX", 4, "kWh"),
    _item(0x00020000, "(当前)反向有功总电能", "电能", "XXXXXX.XX", 4, "kWh"),
)

_M = "手动读取"
ADDRESS_ITEM = _item(0x04000401, "通信地址", _M, "NNNNNNNNNNNN", 6)

MANUAL_ITEMS: tuple[DataItem, ...] = (
    _item(0x02060100, "A相功率因数", _M, "X.XXX", 2, "", True),
    _item(0x02060200, "B相功率因数", _M, "X.XXX", 2, "", True),
    _item(0x02060300, "C相功率因数", _M, "X.XXX", 2, "", True),
    _item(0x02040000, "瞬时总无功功率", _M, "XX.XXXX", 3, "kvar", True),
    _item(0x02040100, "瞬时A相无功功率", _M, "XX.XXXX", 3, "kvar", True),
    _item(0x02040200, "瞬时B相无功功率", _M, "XX.XXXX", 3, "kvar", True),
    _item(0x02040300, "瞬时C相无功功率", _M, "XX.XXXX", 3, "kvar", True),
    _item(0x02050000, "瞬时总视在功率", _M, "XX.XXXX", 3, "kVA", True),
    _item(0x02050100, "瞬时A相视在功率", _M, "XX.XXXX", 3, "kVA", True),
    _item(0x02050200, "瞬时B相视在功率", _M, "XX.XXXX", 3, "kVA", True),
    _item(0x02050300, "瞬时C相视在功率", _M, "XX.XXXX", 3, "kVA", True),
    _item(0x0201FF00, "电压数据块", _M, "XXX.X", 2, "V", False, 3),
    _item(0x0202FF00, "电流数据块", _M, "XXX.XXX", 3, "A", True, 3),
    _item(0x0203FF00, "瞬时有功功率数据块", _M, "XX.XXXX", 3, "kW", True, 4),
    ADDRESS_ITEM,
    # 规格书附录 A：04 00 03 07 原文误写为「电流互感器变比」，按上下文为电压互感器变比
    _item(0x04000306, "电流互感器变比", _M, "NNNNNN", 3),
    _item(0x04000307, "电压互感器变比", _M, "NNNNNN", 3),
    _item(0x04000403, "资产管理编码", _M, "ASCII", 32),
    _item(0x04000404, "额定电压", _M, "ASCII", 6),
    _item(0x04000405, "额定电流/基本电流", _M, "ASCII", 6),
    _item(0x04000406, "最大电流", _M, "ASCII", 6),
    _item(0x0400040B, "电表型号", _M, "ASCII", 10),
    _item(0x0400040C, "生产日期", _M, "ASCII", 10),
    _item(0x0400040D, "协议版本号", _M, "ASCII", 16),
)

PROBE_1997 = DataItem(0x9010, "当前正向有功总电能", "电能", "XXXXXX.XX", 4, "kWh",
                      False, Version.V1997)

_ALL = CHECK_ITEMS + MANUAL_ITEMS + (PROBE_1997,)


def find_item(di: int, version: Version = Version.V2007) -> DataItem | None:
    for item in _ALL:
        if item.di == di and item.version is version:
            return item
    return None


def format_di(di: int, version: Version = Version.V2007) -> str:
    size = 4 if version is Version.V2007 else 2
    return di.to_bytes(size, "big").hex(" ").upper()


def parse_di_text(text: str) -> int:
    s = text.strip()
    if s[:2] in ("0x", "0X"):
        s = s[2:]
    s = "".join(s.split())
    if len(s) != 8 or any(ch not in "0123456789abcdefABCDEF" for ch in s):
        raise ValueError("数据标识应为 4 字节（8 位十六进制）")
    return int(s, 16)
