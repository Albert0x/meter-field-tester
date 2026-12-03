"""数据值解码：BCD、符号位、日期时间、ASCII、数据块（设计 §5.4）。"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .catalog import DataItem
from .frame import hexs

__all__ = ["Decoded", "decode_value"]

WEEKDAYS = ("星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六")


@dataclass(frozen=True)
class Decoded:
    text: str
    value: float | str | tuple[float, ...] | None
    ok: bool
    steps: str


def _fail(text: str) -> Decoded:
    return Decoded(text, None, False, text)


def _is_bcd(digits: str) -> bool:
    return all(ch in "0123456789" for ch in digits)


def _with_unit(text: str, unit: str) -> str:
    return f"{text} {unit}" if unit else text


def _decode_number(item: DataItem, payload: bytes) -> Decoded:
    raw_digits = payload[::-1].hex().upper()
    negative = False
    data = bytearray(payload[::-1])
    if item.signed:
        negative = bool(data[0] & 0x80)
        data[0] &= 0x7F
    digits = data.hex().upper()
    if not _is_bcd(digits):
        return _fail(f"非 BCD 数据（{hexs(payload)}）")
    point = item.pattern.find(".")
    if point < 0:
        int_part, frac = digits, ""
    else:
        int_part, frac = digits[:point], digits[point:]
    int_part = int_part.lstrip("0") or "0"
    number = int_part + (f".{frac}" if frac else "")
    if negative:
        number = "-" + number
    text = _with_unit(number, item.unit)
    sign_note = "，最高位为符号位（负）" if negative else ""
    steps = f"倒序 → {raw_digits}{sign_note}，格式 {item.pattern} → {text}"
    return Decoded(text, float(number), True, steps)


def _decode_digits(item: DataItem, payload: bytes) -> Decoded:
    digits = payload[::-1].hex().upper()
    if not _is_bcd(digits):
        return _fail(f"非 BCD 数据（{hexs(payload)}）")
    if item.pattern == "YYMMDDWW":
        week = int(digits[6:8])
        weekday = WEEKDAYS[week] if week < len(WEEKDAYS) else f"星期?({week})"
        text = f"20{digits[0:2]}-{digits[2:4]}-{digits[4:6]} {weekday}"
    elif item.pattern == "hhmmss":
        text = f"{digits[0:2]}:{digits[2:4]}:{digits[4:6]}"
    else:
        text = digits
    return Decoded(text, text, True, f"倒序 → {digits}，格式 {item.pattern} → {text}")


def _decode_single(item: DataItem, payload: bytes) -> Decoded:
    if item.pattern == "ASCII":
        text = payload[::-1].decode("ascii", errors="replace").strip(" \x00")
        return Decoded(text, text, True, f"倒序 → ASCII → {text}")
    if "X" in item.pattern:
        return _decode_number(item, payload)
    return _decode_digits(item, payload)


def decode_value(item: DataItem, payload: bytes) -> Decoded:
    size = item.length
    if item.count > 1:
        if not payload or len(payload) % size:
            return _fail(f"长度不符：应为 {size} 字节的整数倍，收到 {len(payload)} 字节（{hexs(payload)}）")
        single = replace(item, count=1)
        parts = [_decode_single(single, payload[i:i + size]) for i in range(0, len(payload), size)]
        for part in parts:
            if not part.ok:
                return part
        text = " / ".join(p.text for p in parts)
        return Decoded(text, tuple(p.value for p in parts), True,
                       f"按 {size} 字节切分为 {len(parts)} 项 → {text}")
    if len(payload) != size:
        return _fail(f"长度不符：应为 {size} 字节，收到 {len(payload)} 字节（{hexs(payload)}）")
    return _decode_single(item, payload)
