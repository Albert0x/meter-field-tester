"""传输层接口：只负责收发字节，与协议无关（设计 §5.1）。"""
from __future__ import annotations

from abc import ABC, abstractmethod

__all__ = ["TransportError", "Transport"]


class TransportError(Exception):
    """串口打不开、被拔出等底层错误。"""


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
    def name(self) -> str: ...

    def describe(self) -> str:
        return f"{self.name} {self.baudrate} 8E1"
