"""传输层接口：只负责收发字节，与协议无关（设计 §5.1）。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

__all__ = ["TransportError", "Transport", "SerialFormat", "FORMAT_8E1", "FORMAT_8N1", "FORMATS"]


class TransportError(Exception):
    """串口打不开、被拔出等底层错误。"""


@dataclass(frozen=True)
class SerialFormat:
    """字符格式：数据位 + 校验位（N/E/O）+ 停止位，文本形式如 8E1。"""
    bytesize: int = 8
    parity: str = "E"
    stopbits: int = 1

    def __post_init__(self) -> None:
        if self.bytesize not in (7, 8) or self.parity not in ("N", "E", "O") or self.stopbits not in (1, 2):
            raise ValueError(f"不支持的串口格式 {self.bytesize}{self.parity}{self.stopbits}")

    def __str__(self) -> str:
        return f"{self.bytesize}{self.parity}{self.stopbits}"

    @classmethod
    def parse(cls, text: str) -> SerialFormat:
        s = text.strip().upper()
        if len(s) != 3 or not s[0].isdigit() or not s[2].isdigit():
            raise ValueError(f"串口格式应形如 8E1，收到「{text}」")
        return cls(int(s[0]), s[1], int(s[2]))

    @property
    def bits_per_char(self) -> int:
        """一个字符在线路上占的位数（起始位 + 数据位 + 校验位 + 停止位）。"""
        return 1 + self.bytesize + (0 if self.parity == "N" else 1) + self.stopbits


FORMAT_8E1 = SerialFormat(8, "E", 1)   # DL/T 645 规定
FORMAT_8N1 = SerialFormat(8, "N", 1)   # Modbus 电表最常见
FORMATS: tuple[SerialFormat, ...] = (FORMAT_8E1, FORMAT_8N1, SerialFormat(8, "O", 1), SerialFormat(8, "N", 2))


class Transport(ABC):
    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @abstractmethod
    def write(self, data: bytes) -> None: ...

    @abstractmethod
    def read(self, timeout: float) -> bytes:
        """最多等 timeout 秒拿到至少 1 字节，返回当前可读的全部字节；超时返回 b""。"""

    @abstractmethod
    def reset_input(self) -> None: ...

    @property
    @abstractmethod
    def baudrate(self) -> int: ...

    @abstractmethod
    def set_baudrate(self, baud: int) -> None: ...

    @property
    @abstractmethod
    def serial_format(self) -> SerialFormat: ...

    @abstractmethod
    def set_format(self, fmt: SerialFormat) -> None: ...

    @property
    @abstractmethod
    def name(self) -> str: ...

    def describe(self) -> str:
        return f"{self.name} {self.baudrate} {self.serial_format}"
