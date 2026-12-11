"""把 Modbus RTU 帧拆成「字节片段 + 中文含义」，供报文日志逐字段显示。"""
from __future__ import annotations

from ..annotate import Segment
from .codes import explain_exception
from .frame import FUNC_NAMES, MbFrame, crc16, parse_request, register_ref

__all__ = ["annotate_request", "annotate_response"]


def _func_text(func: int) -> str:
    return FUNC_NAMES.get(func, f"功能码 {func:02X}H")


def _crc_segment(raw: bytes) -> Segment:
    calc = crc16(raw[:-2])
    ok = calc == int.from_bytes(raw[-2:], "little")
    mark = "✓" if ok else f"✗（计算 {calc & 0xFF:02X} {calc >> 8:02X}）"
    return Segment(raw[-2:], f"CRC 校验（低字节在前）{mark}")


def annotate_request(raw: bytes) -> tuple[Segment, ...]:
    req = parse_request(raw)
    if req is None:
        return (Segment(raw, "（不是合法的读请求）"),)
    ref = register_ref(req.func, req.start)
    return (
        Segment(raw[0:1], f"站号 {req.slave}"),
        Segment(raw[1:2], f"功能码：主站请求 · {_func_text(req.func)}"),
        Segment(raw[2:4], f"起始地址 {req.start}（{req.start:04X}H，0 基协议地址，习惯编号 {ref}）"),
        Segment(raw[4:6], f"寄存器数量 {req.count}"),
        _crc_segment(raw),
    )


def annotate_response(frame: MbFrame, request_slave: int, start: int,
                      skipped: bytes = b"") -> tuple[Segment, ...]:
    segs: list[Segment] = []
    if skipped:
        segs.append(Segment(skipped, f"杂散字节 {len(skipped)} 个（不属于应答帧，已跳过）"))
    raw = frame.raw
    if frame.slave == request_slave:
        segs.append(Segment(raw[0:1], f"站号 {frame.slave} ✓ 与请求一致"))
    else:
        segs.append(Segment(raw[0:1], f"站号 {frame.slave} ✗ 与请求不符（请求 {request_slave}）"))
    if frame.is_exception:
        code = frame.exception_code or 0
        segs.append(Segment(raw[1:2], f"功能码：从站应答 · 异常（{frame.base_func:02X}H + 80H）"))
        segs.append(Segment(raw[2:3], f"异常码 {code:02X}H：{explain_exception(code)}"))
    else:
        segs.append(Segment(raw[1:2], f"功能码：从站应答 · 正常 · {_func_text(frame.func)}"))
        n = frame.data[0]
        segs.append(Segment(raw[2:3], f"字节数 {n}（{n // 2} 个寄存器）"))
        regs = frame.registers
        for i in range(0, len(regs) - 1, 2):
            word = int.from_bytes(regs[i:i + 2], "big")
            addr = start + i // 2
            segs.append(Segment(regs[i:i + 2], f"寄存器 {addr}（{register_ref(frame.func, addr)}）"
                                               f" = {word:04X}H = {word}"))
    segs.append(_crc_segment(raw))
    return tuple(segs)
