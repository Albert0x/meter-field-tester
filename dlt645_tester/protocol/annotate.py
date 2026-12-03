"""把一帧拆成「字节片段 + 中文含义」，供报文日志逐字段显示（设计 §5.9）。"""
from __future__ import annotations

from dataclasses import dataclass

from .catalog import find_item, format_di
from .codes import Version, describe_control, explain_control, explain_err
from .decode import decode_value
from .frame import WILDCARD_ADDRESS, Frame, decode_address, hexs

__all__ = ["Segment", "annotate"]

READ_FUNCS = {Version.V2007: (0x11, 0x12), Version.V1997: (0x01,)}
FOLLOW_FUNC = 0x12
READ_ADDRESS_FUNC = 0x13


@dataclass(frozen=True)
class Segment:
    raw: bytes
    meaning: str


def _address_meaning(frame: Frame, from_slave: bool, request_address: str | None) -> str:
    addr = frame.address
    if addr == WILDCARD_ADDRESS:
        return "地址 = AA AA AA AA AA AA（通配地址）"
    if not from_slave or request_address is None:
        return f"地址 = {addr}（低字节在前）"
    if request_address == WILDCARD_ADDRESS:
        return f"地址 = {addr}（电表实际地址）"
    if addr == request_address:
        return f"地址 = {addr} ✓ 与请求一致"
    return f"地址 = {addr} ✗ 与请求不符（请求 {request_address}）"


def _di_name(di: int, version: Version) -> str:
    item = find_item(di, version)
    return f"「{item.name}」" if item else ""


def _data_segments(frame: Frame, version: Version) -> list[Segment]:
    wire, plain = frame.data_wire, frame.data
    info = explain_control(frame.control, version)
    di_len = 4 if version is Version.V2007 else 2
    is_read = info.func in READ_FUNCS[version]
    is_follow = version is Version.V2007 and info.func == FOLLOW_FUNC
    generic = [Segment(wire, f"数据（减33H → {hexs(plain)}）")]

    if info.from_slave and info.abnormal:
        err = plain[0]
        bits = "、".join(f"Bit{b} {t}" for b, t in explain_err(err))
        return [Segment(wire, f"错误信息字（减33H → {err:02X}" + (f" = {bits}）" if bits else "）"))]
    if info.from_slave and version is Version.V2007 and info.func == READ_ADDRESS_FUNC:
        return [Segment(wire, f"通信地址（减33H → {hexs(plain)}）= {decode_address(plain)}")]
    if not is_read or len(plain) < di_len:
        return generic

    di = int.from_bytes(plain[:di_len], "little")
    segments: list[Segment] = []
    if not info.from_slave:
        segments.append(Segment(wire[:di_len], f"数据标识（减33H → {hexs(plain[:di_len])}，倒序 → "
                                               f"{format_di(di, version)}{_di_name(di, version)}）"))
        if is_follow and len(plain) > di_len:
            segments.append(Segment(wire[di_len:di_len + 1], f"帧序号 {plain[di_len]}"))
        return segments

    segments.append(Segment(wire[:di_len], f"数据标识 {format_di(di, version)}{_di_name(di, version)}"))
    end = len(plain) - 1 if is_follow else len(plain)
    payload, payload_wire = plain[di_len:end], wire[di_len:end]
    if payload:
        item = find_item(di, version)
        if info.has_follow or is_follow:
            meaning = f"数据片段（减33H → {hexs(payload)}），收齐全部后续帧后拼接解码"
        elif item is None:
            meaning = f"数据（减33H → {hexs(payload)}）：未收录的数据项，按原始字节显示"
        else:
            decoded = decode_value(item, payload)
            if decoded.ok:
                meaning = f"数据（减33H → {hexs(payload)}，{decoded.steps}）"
            else:
                meaning = f"数据（减33H → {hexs(payload)}）：{decoded.text}"
        segments.append(Segment(payload_wire, meaning))
    if is_follow and len(plain) > di_len:
        segments.append(Segment(wire[-1:], f"帧序号 {plain[-1]}"))
    return segments


def annotate(frame: Frame, version: Version, request_address: str | None = None) -> list[Segment]:
    raw = frame.raw
    length = raw[9]
    from_slave = bool(frame.control & 0x80)
    segments: list[Segment] = []
    if frame.preamble:
        segments.append(Segment(frame.preamble, "前导字节" if from_slave else "前导唤醒字节"))
    segments += [
        Segment(raw[0:1], "帧起始"),
        Segment(raw[1:7], _address_meaning(frame, from_slave, request_address)),
        Segment(raw[7:8], "帧起始"),
        Segment(raw[8:9], "控制码：" + describe_control(frame.control, version)),
        Segment(raw[9:10], f"数据长度 {length} 字节"),
    ]
    if length:
        segments += _data_segments(frame, version)
    segments += [
        Segment(raw[10 + length:11 + length], "校验和 ✓"),
        Segment(raw[11 + length:12 + length], "帧结束"),
    ]
    return segments
