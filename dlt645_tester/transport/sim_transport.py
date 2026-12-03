"""内置模拟电表：无需硬件即可演示和测试全部功能。"""
from __future__ import annotations

import time
from datetime import datetime
from enum import Enum

from ..protocol.frame import (
    WILDCARD_ADDRESS, ParseStatus, build_frame, encode_address, parse_frame,
)
from .base import Transport, TransportError

__all__ = ["SimScenario", "SimTransport", "GARBLE_BYTES"]

GARBLE_BYTES: bytes = bytes.fromhex("007F80F00F")
ERR_NO_DATA = b"\x02"
FOLLOW_DI = 0x04000403
SINGLE_PHASE_UNSUPPORTED = {
    0x02010200, 0x02010300, 0x02020200, 0x02020300,
    0x02030200, 0x02030300, 0x02060200, 0x02060300,
}
BLOCK_DIS = {0x0201FF00, 0x0202FF00, 0x0203FF00}


class SimScenario(Enum):
    THREE_PHASE_2007 = "2007 三相表"
    SINGLE_PHASE_2007 = "2007 单相表"
    METER_1997 = "1997 旧表"
    SILENT = "无应答"


def _bcd(digits: str) -> bytes:
    return bytes.fromhex(digits)[::-1]


def _ascii(text: str, size: int) -> bytes:
    return text.encode("ascii").ljust(size, b"\x00")[::-1]


_STATIC_VALUES: dict[int, bytes] = {
    0x02010100: _bcd("2201"), 0x02010200: _bcd("2198"), 0x02010300: _bcd("2213"),
    0x02020100: _bcd("001234"), 0x02020200: _bcd("001198"), 0x02020300: _bcd("001305"),
    0x02030000: _bcd("008123"), 0x02030100: _bcd("002701"),
    0x02030200: _bcd("002632"), 0x02030300: _bcd("002790"),
    0x02060000: _bcd("0987"), 0x02060100: _bcd("0987"),
    0x02060200: _bcd("0987"), 0x02060300: _bcd("0987"),
    0x02040000: _bcd("001234"), 0x02050000: _bcd("008216"),
    0x02800002: _bcd("5001"),
    0x00000000: _bcd("01234567"), 0x00010000: _bcd("01234012"), 0x00020000: _bcd("00000555"),
    0x04000403: _ascii("SIM-ASSET-0001", 32),
    0x04000404: _ascii("220V", 6),
    0x04000405: _ascii("5(60)A", 6),
    0x04000406: _ascii("60A", 6),
    0x0400040B: _ascii("SIM-645", 10),
    0x0400040C: _ascii("2026-01-01", 10),
    0x0400040D: _ascii("DL/T645-2007", 16),
}
_BLOCKS = {
    0x0201FF00: (0x02010100, 0x02010200, 0x02010300),
    0x0202FF00: (0x02020100, 0x02020200, 0x02020300),
    0x0203FF00: (0x02030000, 0x02030100, 0x02030200, 0x02030300),
}


class SimTransport(Transport):
    def __init__(self, scenario: SimScenario = SimScenario.THREE_PHASE_2007, *,
                 address: str = "000012345678", meter_baud: int | None = None,
                 baudrate: int = 2400, echo: bool = False, garble: bool = False,
                 chunk_size: int = 0, delay: float = 0.0,
                 fail_after_writes: int | None = None, reply_address: str | None = None,
                 reply_di: int | None = None, address_reply_data: bytes | None = None):
        self.scenario = scenario
        self.reply_di = reply_di                      # 测试用：不论请求什么，都按这个数据标识应答
        self.address_reply_data = address_reply_data  # 测试用：读通信地址应答的数据域
        self.address = address
        self.meter_baud = meter_baud or (1200 if scenario is SimScenario.METER_1997 else 2400)
        self._baudrate = baudrate
        self.echo = echo
        self.garble = garble
        self.chunk_size = chunk_size
        self.delay = delay
        self.fail_after_writes = fail_after_writes
        self.reply_address = reply_address
        self._open = False
        self._writes = 0
        self._rx = bytearray()
        self._available_at = 0.0
        self._pending_follow: tuple[int, bytes] | None = None

    # --- Transport 接口 ---
    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open

    def write(self, data: bytes) -> None:
        if not self._open:
            raise TransportError("串口未打开")
        if self.fail_after_writes is not None and self._writes >= self.fail_after_writes:
            self._open = False
            raise TransportError("模拟断开")
        self._writes += 1
        queued = bytes(data) if self.echo else b""
        if self._baudrate == self.meter_baud:
            reply = self._reply(data)
            if self.garble and reply:
                reply = GARBLE_BYTES
            queued += reply
        self._rx += queued
        self._available_at = time.monotonic() + self.delay

    def read(self, timeout: float) -> bytes:
        if not self._open:
            raise TransportError("串口未打开")
        now = time.monotonic()
        end = now + max(timeout, 0)
        if self._rx and self._available_at <= end:
            wait = self._available_at - now
        else:
            wait = end - now
        if wait > 0:
            time.sleep(wait)
        if not self._rx or time.monotonic() < self._available_at:
            return b""
        size = self.chunk_size or len(self._rx)
        chunk = bytes(self._rx[:size])
        del self._rx[:size]
        return chunk

    def reset_input(self) -> None:
        self._rx.clear()

    @property
    def baudrate(self) -> int:
        return self._baudrate

    def set_baudrate(self, baud: int) -> None:
        self._baudrate = baud

    @property
    def name(self) -> str:
        return f"模拟电表（{self.scenario.value}）"

    # --- 电表行为 ---
    def _values(self) -> dict[int, bytes]:
        now = datetime.now()
        values = dict(_STATIC_VALUES)
        values[0x04000401] = encode_address(self.address)
        values[0x04000402] = encode_address(self.address)
        values[0x04000101] = _bcd(f"{now:%y%m%d}{(now.weekday() + 1) % 7:02d}")
        values[0x04000102] = _bcd(f"{now:%H%M%S}")
        for block, parts in _BLOCKS.items():
            values[block] = b"".join(values[p] for p in parts)
        return values

    def _reply(self, data: bytes) -> bytes:
        parsed = parse_frame(data)
        if parsed.status is not ParseStatus.OK:
            return b""
        frame = parsed.frame
        if self.scenario is SimScenario.SILENT:
            return b""
        if self.scenario is SimScenario.METER_1997:
            return self._reply_1997(frame)
        return self._reply_2007(frame)

    def _responder(self, address: str, allow_wildcard: bool) -> str | None:
        if self.reply_address is not None:
            return self.reply_address
        if address == self.address or (allow_wildcard and address == WILDCARD_ADDRESS):
            return self.address
        return None

    def _reply_2007(self, frame) -> bytes:
        control = frame.control
        if control == 0x13:
            if frame.address != WILDCARD_ADDRESS:
                return b""
            addr = self.reply_address or self.address
            data = encode_address(self.address) if self.address_reply_data is None else self.address_reply_data
            return build_frame(addr, 0x93, data)
        addr = self._responder(frame.address, allow_wildcard=False)
        if addr is None:
            return b""
        if control == 0x11 and len(frame.data) >= 4:
            di_bytes = frame.data[:4]
            if self.reply_di is not None:
                di_bytes = self.reply_di.to_bytes(4, "little")
            di = int.from_bytes(di_bytes, "little")
            single = self.scenario is SimScenario.SINGLE_PHASE_2007
            if single and (di in SINGLE_PHASE_UNSUPPORTED or di in BLOCK_DIS):
                return build_frame(addr, 0xD1, ERR_NO_DATA)
            value = self._values().get(di)
            if value is None:
                return build_frame(addr, 0xD1, ERR_NO_DATA)
            if di == FOLLOW_DI:
                self._pending_follow = (di, value[16:])
                return build_frame(addr, 0xB1, di_bytes + value[:16])
            return build_frame(addr, 0x91, di_bytes + value)
        if control == 0x12 and len(frame.data) >= 5:
            di_bytes, seq = frame.data[:4], frame.data[4]
            di = int.from_bytes(di_bytes, "little")
            if self._pending_follow and self._pending_follow[0] == di and seq == 1:
                rest = self._pending_follow[1]
                self._pending_follow = None
                return build_frame(addr, 0x92, di_bytes + rest + bytes([seq]))
            return build_frame(addr, 0xD2, ERR_NO_DATA)
        return b""

    def _reply_1997(self, frame) -> bytes:
        if frame.control != 0x01 or len(frame.data) < 2:
            return b""
        addr = self._responder(frame.address, allow_wildcard=True)
        if addr is None:
            return b""
        di_bytes = frame.data[:2]
        if int.from_bytes(di_bytes, "little") == 0x9010:
            return build_frame(addr, 0x81, di_bytes + _bcd("01234567"))
        return build_frame(addr, 0xC1, ERR_NO_DATA)
