"""模拟设备公共部分：收发时序、回显、乱码、分块、断开等故障注入。具体协议的应答由子类实现。"""
from __future__ import annotations

import time
from abc import abstractmethod

from .base import SerialFormat, Transport, TransportError

__all__ = ["GARBLE_BYTES", "SimBase"]

GARBLE_BYTES: bytes = bytes.fromhex("007F80F00F")


class SimBase(Transport):
    """只有当前波特率和字符格式都与「设备」一致时才应答，模拟现场参数不对时设备不回的情形。"""

    def __init__(self, *, meter_baud: int, meter_format: SerialFormat, baudrate: int,
                 fmt: SerialFormat, echo: bool, garble: bool, chunk_size: int, delay: float,
                 fail_after_writes: int | None):
        self.meter_baud = meter_baud
        self.meter_format = meter_format
        self._baudrate = baudrate
        self._format = fmt
        self.echo = echo
        self.garble = garble
        self.chunk_size = chunk_size
        self.delay = delay
        self.fail_after_writes = fail_after_writes
        self._open = False
        self._writes = 0
        self._rx = bytearray()
        self._available_at = 0.0

    @abstractmethod
    def _reply(self, data: bytes) -> bytes:
        """按收到的请求生成应答字节；不应答时返回 b""。"""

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
        if self._baudrate == self.meter_baud and self._format == self.meter_format:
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
    def serial_format(self) -> SerialFormat:
        return self._format

    def set_format(self, fmt: SerialFormat) -> None:
        self._format = fmt
