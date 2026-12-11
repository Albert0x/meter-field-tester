"""pyserial 串口实现：波特率与字符格式（数据位/校验/停止位）可配，缺省 2400 8E1。"""
from __future__ import annotations

import time

import serial
from serial.tools import list_ports as _list_ports

from .base import FORMAT_8E1, SerialFormat, Transport, TransportError

__all__ = ["list_ports", "SerialTransport"]


def list_ports() -> list[tuple[str, str]]:
    ports = sorted(_list_ports.comports(), key=lambda p: p.device)
    return [(p.device, f"{p.device} - {p.description}") for p in ports]


# 固定的短读超时，只在打开时设置一次。pyserial 在 Windows 上每次改 timeout 都会重新配置整个端口
# （SetCommTimeouts + SetCommState），在 USB 转换器上可能干扰正在到达的字节，所以等待循环放在 Python 里做。
READ_SLICE_S = 0.05


def fmt_bytesize(fmt: SerialFormat) -> int:
    return serial.SEVENBITS if fmt.bytesize == 7 else serial.EIGHTBITS


def fmt_stopbits(fmt: SerialFormat) -> float:
    return serial.STOPBITS_TWO if fmt.stopbits == 2 else serial.STOPBITS_ONE


def _error(exc: Exception) -> TransportError:
    return TransportError(f"串口读写失败，可能已拔出（{exc}）")


class SerialTransport(Transport):
    def __init__(self, port: str, baudrate: int = 2400, fmt: SerialFormat = FORMAT_8E1):
        self._port = port
        self._baudrate = baudrate
        self._format = fmt
        self._serial: serial.Serial | None = None

    def open(self) -> None:
        try:
            self._serial = serial.Serial(
                port=self._port,
                baudrate=self._baudrate,
                bytesize=fmt_bytesize(self._format),
                parity=self._format.parity,
                stopbits=fmt_stopbits(self._format),
                timeout=READ_SLICE_S,
            )
        except (serial.SerialException, OSError, ValueError) as exc:
            self._serial = None
            raise TransportError(
                f"无法打开 {self._port}：串口不存在或被其他程序占用（{exc}）") from exc

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except (serial.SerialException, OSError):
                pass
            self._serial = None

    @property
    def is_open(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def _require(self) -> serial.Serial:
        if self._serial is None:
            raise TransportError("串口未打开")
        return self._serial

    def write(self, data: bytes) -> None:
        ser = self._require()
        try:
            ser.write(data)
            ser.flush()
        except (serial.SerialException, OSError) as exc:
            raise _error(exc) from exc

    def read(self, timeout: float) -> bytes:
        ser = self._require()
        deadline = time.monotonic() + max(timeout, 0)
        try:
            while True:
                first = ser.read(1)          # 每次最多阻塞 READ_SLICE_S
                if first:
                    break
                if time.monotonic() >= deadline:
                    return b""
            waiting = ser.in_waiting
            return first + (ser.read(waiting) if waiting else b"")
        except (serial.SerialException, OSError) as exc:
            raise _error(exc) from exc

    def reset_input(self) -> None:
        ser = self._require()
        try:
            ser.reset_input_buffer()
        except (serial.SerialException, OSError) as exc:
            raise _error(exc) from exc

    @property
    def baudrate(self) -> int:
        return self._baudrate

    def set_baudrate(self, baud: int) -> None:
        self._baudrate = baud
        if self._serial is not None:
            try:
                self._serial.baudrate = baud
            except (serial.SerialException, OSError, ValueError) as exc:
                raise _error(exc) from exc

    @property
    def serial_format(self) -> SerialFormat:
        return self._format

    def set_format(self, fmt: SerialFormat) -> None:
        self._format = fmt
        if self._serial is not None:
            try:
                self._serial.bytesize = fmt_bytesize(fmt)
                self._serial.parity = fmt.parity
                self._serial.stopbits = fmt_stopbits(fmt)
            except (serial.SerialException, OSError, ValueError) as exc:
                raise _error(exc) from exc

    @property
    def name(self) -> str:
        return self._port
