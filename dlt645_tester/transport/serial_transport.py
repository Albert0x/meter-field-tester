"""pyserial 串口实现：8 数据位、偶校验、1 停止位。"""
from __future__ import annotations

import serial
from serial.tools import list_ports as _list_ports

from .base import Transport, TransportError

__all__ = ["list_ports", "SerialTransport"]


def list_ports() -> list[tuple[str, str]]:
    ports = sorted(_list_ports.comports(), key=lambda p: p.device)
    return [(p.device, f"{p.device} - {p.description}") for p in ports]


def _error(exc: Exception) -> TransportError:
    return TransportError(f"串口已断开或无法访问：{exc}")


class SerialTransport(Transport):
    def __init__(self, port: str, baudrate: int = 2400):
        self._port = port
        self._baudrate = baudrate
        self._serial: serial.Serial | None = None

    def open(self) -> None:
        try:
            self._serial = serial.Serial(
                port=self._port,
                baudrate=self._baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_EVEN,
                stopbits=serial.STOPBITS_ONE,
                timeout=0,
            )
        except (serial.SerialException, OSError, ValueError) as exc:
            self._serial = None
            raise _error(exc) from exc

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
        try:
            ser.timeout = max(timeout, 0)
            first = ser.read(1)
            if not first:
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
    def name(self) -> str:
        return self._port
