"""Modbus 寄存器值解码：数据类型、字序、倍率。

字序以 32 位值的 4 个字节 A B C D（A 为最高字节）在线路上的排列命名：
- ABCD：高字在前、字内高字节在前（标准大端）
- CDAB：低字在前、字内高字节在前（很多电表的"字交换"）
- BADC：高字在前、字内字节交换
- DCBA：完全小端
16 位类型只看字内是否交换：ABCD/CDAB 不交换，BADC/DCBA 交换。
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from ..decode import Decoded
from ..frame import hexs
from .frame import ALLOWED_FUNCS

__all__ = [
    "DTYPES", "ORDERS", "ModbusPoint", "decode_point", "format_number", "describe_registers",
    "EXPLORE_COLUMNS", "interpret",
]

# 类型 → (寄存器数, struct 格式, 中文名)
DTYPES: dict[str, tuple[int, str, str]] = {
    "u16": (1, ">H", "无符号16位"),
    "i16": (1, ">h", "有符号16位"),
    "u32": (2, ">I", "无符号32位"),
    "i32": (2, ">i", "有符号32位"),
    "f32": (2, ">f", "32位浮点"),
}
ORDERS = ("ABCD", "CDAB", "BADC", "DCBA")
_ORDER_INDEX = {"ABCD": (0, 1, 2, 3), "CDAB": (2, 3, 0, 1), "BADC": (1, 0, 3, 2), "DCBA": (3, 2, 1, 0)}


@dataclass(frozen=True)
class ModbusPoint:
    name: str
    func: int              # 03 或 04
    address: int           # 0 基协议地址
    dtype: str = "u16"
    order: str = "ABCD"
    scale: float = 1.0
    unit: str = ""

    def __post_init__(self) -> None:
        if self.func not in ALLOWED_FUNCS:
            raise ValueError(f"只允许功能码 03H/04H，收到 {self.func:02X}H")
        if self.dtype not in DTYPES:
            raise ValueError(f"未知数据类型 {self.dtype}")
        if self.order not in ORDERS:
            raise ValueError(f"未知字序 {self.order}")
        if not 0 <= self.address <= 0xFFFF or self.address + self.count > 0x10000:
            raise ValueError("寄存器地址应为 0–65535")
        if not math.isfinite(self.scale):
            raise ValueError("倍率应为有限数值")

    @property
    def count(self) -> int:
        return DTYPES[self.dtype][0]


def format_number(value: float) -> str:
    """显示用：整数不带小数；一般值最多 4 位小数；极小/极大值用科学计数法。

    极小值不能四舍五入成 0：字序选错时浮点数常解出 1e-23 这类值，显示 0 会掩盖「字序不对」。
    """
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    if abs(value) < 1e-4 or abs(value) >= 1e15:
        return f"{value:.4g}"
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _reorder(raw: bytes, order: str) -> bytes:
    if len(raw) == 2:
        return raw[::-1] if order in ("BADC", "DCBA") else raw
    return bytes(raw[i] for i in _ORDER_INDEX[order])


def decode_point(point: ModbusPoint, registers: bytes) -> Decoded:
    size = point.count * 2
    if len(registers) != size:
        text = f"数据长度不符：应为 {size} 字节，收到 {len(registers)} 字节"
        return Decoded(text, None, False, text)
    count, fmt, type_name = DTYPES[point.dtype]
    ordered = _reorder(registers, point.order)
    value = struct.unpack(fmt, ordered)[0]
    steps = f"寄存器 {hexs(registers)} → {type_name}"
    if count == 2 or point.order in ("BADC", "DCBA"):
        steps += f" 字序 {point.order} → {hexs(ordered)}"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            text = f"非法浮点数（{hexs(ordered)}）"
            return Decoded(text, None, False, steps + " → " + text)
        value = float(f"{value:.7g}")   # 32 位浮点只有约 7 位有效数字，去掉 12340.1201 这类尾差
    steps += f" → {format_number(value)}"
    if point.scale != 1:
        value = value * point.scale
        if not math.isfinite(value):
            text = "倍率换算结果超出数值范围"
            return Decoded(text, None, False, f"{steps} × {format_number(point.scale)} → {text}")
        steps += f" × {format_number(point.scale)} → {format_number(value)}"
    text = format_number(value) + (f" {point.unit}" if point.unit else "")
    return Decoded(text, float(value), True, steps)


def describe_registers(start: int, registers: bytes) -> str:
    """原始读取的显示文本：每个寄存器的十六进制与无符号十进制。"""
    parts = []
    for i in range(0, len(registers) - 1, 2):
        word = int.from_bytes(registers[i:i + 2], "big")
        parts.append(f"[{start + i // 2}]={word:04X}H({word})")
    return " ".join(parts) if parts else "（无数据）"


# 寄存器探查：同一段数据按多种类型/字序同时解读，帮助对照说明书确认地址、类型和字序
EXPLORE_COLUMNS = ("u16", "i16", "f32 ABCD", "f32 CDAB", "i32 ABCD", "i32 CDAB", "u32 ABCD", "u32 CDAB")


def _fmt_any(fmt: str, raw: bytes) -> str:
    value = struct.unpack(fmt, raw)[0]
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return "—"
        value = float(f"{value:.7g}")
    return format_number(value)


def interpret(registers: bytes) -> list[tuple[str, ...]]:
    """每个寄存器一行，列同 EXPLORE_COLUMNS；32 位列用「本寄存器 + 下一个寄存器」，最后一个为「—」。"""
    words = [registers[i:i + 2] for i in range(0, len(registers) - 1, 2)]
    rows = []
    for i, w in enumerate(words):
        cells = [_fmt_any(">H", w), _fmt_any(">h", w)]
        if i + 1 < len(words):
            abcd = w + words[i + 1]
            cdab = words[i + 1] + w
            cells += [_fmt_any(">f", abcd), _fmt_any(">f", cdab), _fmt_any(">i", abcd), _fmt_any(">i", cdab),
                      _fmt_any(">I", abcd), _fmt_any(">I", cdab)]
        else:
            cells += ["—"] * 6
        rows.append(tuple(cells))
    return rows
