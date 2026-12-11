"""内置模拟 Modbus RTU 电表（演示和测试用，缺省站号 1、9600 8N1）。

寄存器表是虚构的「通用三相表」，不对应任何真实品牌：
- 03H 保持寄存器 0–19：Ua Ub Uc Ia Ib Ic P PF F E，各为 32 位浮点（ABCD），每项 2 个寄存器
- 03H 保持寄存器 256/257：PT 变比、CT 变比（无符号 16 位）
- 04H 输入寄存器 0–2：Ua Ub Uc × 10（无符号 16 位）
读到未定义的寄存器回异常码 02H，数量超范围回 03H，其他功能码回 01H。
"""
from __future__ import annotations

import struct

from ..protocol.modbus.frame import MAX_READ_COUNT, crc16, parse_request, with_crc
from .base import FORMAT_8N1, SerialFormat
from .sim_base import SimBase

__all__ = ["SimModbusTransport", "SIM_HOLDING", "SIM_INPUT"]


def _f32(value: float) -> list[int]:
    raw = struct.pack(">f", value)
    return [int.from_bytes(raw[0:2], "big"), int.from_bytes(raw[2:4], "big")]


def _build_holding() -> dict[int, int]:
    # 二次侧读数（CT 400/5）：电流在 5A 以内，P ≈ ΣU×I×PF；E 为一次值
    values = (220.1, 219.8, 221.3, 3.86, 3.74, 4.08, 2.541, 0.987, 50.01, 12340.12)
    regs: dict[int, int] = {}
    for i, v in enumerate(values):
        hi, lo = _f32(v)
        regs[2 * i], regs[2 * i + 1] = hi, lo
    regs[256] = 1     # PT 变比
    regs[257] = 80    # CT 变比（400/5）
    return regs


SIM_HOLDING: dict[int, int] = _build_holding()
SIM_INPUT: dict[int, int] = {0: 2201, 1: 2198, 2: 2213}


class SimModbusTransport(SimBase):
    def __init__(self, *, slave: int = 1, meter_baud: int = 9600, meter_format: SerialFormat = FORMAT_8N1,
                 baudrate: int = 9600, fmt: SerialFormat = FORMAT_8N1, echo: bool = False,
                 garble: bool = False, chunk_size: int = 0, delay: float = 0.0,
                 fail_after_writes: int | None = None, reply_slave: int | None = None,
                 corrupt_crc: bool = False, silent: bool = False):
        super().__init__(meter_baud=meter_baud, meter_format=meter_format, baudrate=baudrate, fmt=fmt,
                         echo=echo, garble=garble, chunk_size=chunk_size, delay=delay,
                         fail_after_writes=fail_after_writes)
        self.slave = slave
        self.reply_slave = reply_slave    # 测试用：以这个站号应答（模拟总线上其他设备）
        self.corrupt_crc = corrupt_crc    # 测试用：应答 CRC 错
        self.silent = silent

    @property
    def name(self) -> str:
        return f"模拟 Modbus 电表（站号 {self.slave}）"

    def _reply(self, data: bytes) -> bytes:
        if self.silent or len(data) != 8 or crc16(data[:6]) != int.from_bytes(data[6:], "little"):
            return b""
        if data[0] != self.slave:
            return b""
        req = parse_request(data)
        addr = self.reply_slave if self.reply_slave is not None else self.slave
        if req is None or req.func not in (0x03, 0x04):
            return self._finish(bytes([addr, data[1] | 0x80, 0x01]))
        if not 1 <= req.count <= MAX_READ_COUNT:
            return self._finish(bytes([addr, req.func | 0x80, 0x03]))
        table = SIM_HOLDING if req.func == 0x03 else SIM_INPUT
        span = range(req.start, req.start + req.count)
        if any(a not in table for a in span):
            return self._finish(bytes([addr, req.func | 0x80, 0x02]))
        body = b"".join(table[a].to_bytes(2, "big") for a in span)
        return self._finish(bytes([addr, req.func, len(body)]) + body)

    def _finish(self, body: bytes) -> bytes:
        frame = with_crc(body)
        if self.corrupt_crc:
            frame = frame[:-1] + bytes([frame[-1] ^ 0xFF])
        return frame
