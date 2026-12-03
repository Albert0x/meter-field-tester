"""DL/T 645 帧层：地址编码、加减 33H、校验和、组帧、解帧（纯函数，无 I/O）。"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

__all__ = [
    "PREAMBLE", "WILDCARD_ADDRESS", "normalize_address", "encode_address", "decode_address",
    "add33", "sub33", "checksum", "hexs", "build_frame", "build_read_2007",
    "build_read_follow_2007", "build_read_address_2007", "build_read_1997",
    "ParseStatus", "Frame", "ParseResult", "parse_frame",
]

PREAMBLE: bytes = b"\xFE" * 4
WILDCARD_ADDRESS: str = "AAAAAAAAAAAA"
MAX_DATA_LEN = 200
# 主站方向只允许这四种读命令（设计 §2 反目标：工具中不存在任何写入/控制命令）
ALLOWED_MASTER_CONTROLS = frozenset({0x11, 0x12, 0x13, 0x01})


def normalize_address(text: str) -> str:
    """去空格，1–12 位数字，左补 0 到 12 位。"""
    digits = "".join(text.split())
    if not digits:
        raise ValueError("表号不能为空")
    if not digits.isdigit() or not digits.isascii():
        raise ValueError("表号只能包含数字")
    if len(digits) > 12:
        raise ValueError("表号最多 12 位数字")
    return digits.zfill(12)


def encode_address(address: str) -> bytes:
    return bytes.fromhex(address)[::-1]


def decode_address(raw: bytes) -> str:
    return raw[::-1].hex().upper()


def add33(data: bytes) -> bytes:
    return bytes((b + 0x33) & 0xFF for b in data)


def sub33(data: bytes) -> bytes:
    return bytes((b - 0x33) & 0xFF for b in data)


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def hexs(data: bytes) -> str:
    return data.hex(" ").upper()


def build_frame(address: str, control: int, data: bytes = b"", preamble: bool = True) -> bytes:
    if not control & 0x80 and control not in ALLOWED_MASTER_CONTROLS:
        raise ValueError(f"只允许读命令（11H/12H/13H/1997 01H），拒绝组帧控制码 {control:02X}H")
    if len(data) > MAX_DATA_LEN:
        raise ValueError(f"数据域长度不能超过 {MAX_DATA_LEN} 字节")
    body = b"\x68" + encode_address(address) + bytes([0x68, control, len(data)]) + add33(data)
    return (PREAMBLE if preamble else b"") + body + bytes([checksum(body), 0x16])


def build_read_2007(address: str, di: int) -> bytes:
    return build_frame(address, 0x11, di.to_bytes(4, "little"))


def build_read_follow_2007(address: str, di: int, seq: int) -> bytes:
    return build_frame(address, 0x12, di.to_bytes(4, "little") + bytes([seq]))


def build_read_address_2007() -> bytes:
    return build_frame(WILDCARD_ADDRESS, 0x13)


def build_read_1997(address: str, di: int) -> bytes:
    return build_frame(address, 0x01, di.to_bytes(2, "little"))


class ParseStatus(Enum):
    OK = "OK"
    INCOMPLETE = "INCOMPLETE"
    NO_FRAME = "NO_FRAME"
    CHECKSUM_ERROR = "CHECKSUM_ERROR"
    BAD_STRUCTURE = "BAD_STRUCTURE"


@dataclass(frozen=True)
class Frame:
    preamble: bytes
    raw: bytes
    address: str
    control: int
    data: bytes

    @property
    def data_wire(self) -> bytes:
        return self.raw[10:10 + self.raw[9]]


@dataclass(frozen=True)
class ParseResult:
    status: ParseStatus
    frame: Frame | None
    consumed: int
    leading: bytes
    detail: str


def _fail(status: ParseStatus, leading: bytes, detail: str = "") -> ParseResult:
    return ParseResult(status, None, 0, leading, detail)


def parse_frame(buf: bytes) -> ParseResult:
    start = buf.find(0x68)
    if start < 0:
        if any(b != 0xFE for b in buf):
            return _fail(ParseStatus.NO_FRAME, bytes(buf), "未找到帧起始符 68")
        return _fail(ParseStatus.INCOMPLETE, bytes(buf))
    leading = bytes(buf[:start])
    rest = buf[start:]
    if len(rest) < 10:
        return _fail(ParseStatus.INCOMPLETE, leading)
    if rest[7] != 0x68:
        return _fail(ParseStatus.BAD_STRUCTURE, leading, f"第 8 字节应为 68，收到 {rest[7]:02X}")
    length = rest[9]
    total = 12 + length
    if len(rest) < total:
        return _fail(ParseStatus.INCOMPLETE, leading)
    calc = checksum(rest[:10 + length])
    got = rest[10 + length]
    if calc != got:
        return _fail(ParseStatus.CHECKSUM_ERROR, leading, f"校验和错误：计算 {calc:02X}，收到 {got:02X}")
    end = rest[11 + length]
    if end != 0x16:
        return _fail(ParseStatus.BAD_STRUCTURE, leading, f"帧结束符应为 16，收到 {end:02X}")
    raw = bytes(rest[:total])
    preamble_len = len(leading) - len(leading.rstrip(b"\xFE"))
    frame = Frame(
        preamble=leading[len(leading) - preamble_len:],
        raw=raw,
        address=decode_address(raw[1:7]),
        control=raw[8],
        data=sub33(raw[10:10 + length]),
    )
    return ParseResult(ParseStatus.OK, frame, start + total, leading, "")
