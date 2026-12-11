"""Modbus RTU 组帧/解帧与 CRC16。

帧：站号(1) 功能码(1) 数据(N) CRC(2，低字节在前)。
- 读请求（03H/04H）：站号 功能码 起始地址(2，高字节在前) 数量(2) CRC，共 8 字节。
- 正常应答：站号 功能码 字节数 n 寄存器数据(n，每寄存器高字节在前) CRC，共 5+n 字节。
- 异常应答：站号 (功能码|80H) 异常码 CRC，共 5 字节。

RTU 本身以「3.5 字符静默」分帧，但 Windows + USB 转换器上的计时不可靠，所以这里按应答
自带的长度判断帧是否收完，字节间超时只用来判定「不完整」。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

__all__ = [
    "ALLOWED_FUNCS", "FUNC_NAMES", "MAX_READ_COUNT", "crc16", "with_crc", "build_read",
    "MbFrame", "MbParseStatus", "MbParseResult", "parse_response", "parse_request", "register_ref",
]

ALLOWED_FUNCS = frozenset({0x03, 0x04})   # 只读红线：不得加入任何写功能码（05/06/0F/10 等）
FUNC_NAMES = {0x03: "读保持寄存器", 0x04: "读输入寄存器"}
MAX_READ_COUNT = 125                      # 标准规定一次最多读 125 个寄存器


def crc16(data: bytes) -> int:
    """Modbus CRC16（多项式 A001H，初值 FFFFH）。"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def with_crc(body: bytes) -> bytes:
    return bytes(body) + crc16(body).to_bytes(2, "little")


def build_read(slave: int, func: int, start: int, count: int) -> bytes:
    if func not in ALLOWED_FUNCS:
        raise ValueError(f"只允许读功能码 03H/04H，拒绝 {func:02X}H")
    if not 1 <= slave <= 247:
        raise ValueError("站号应为 1–247")
    if not 1 <= count <= MAX_READ_COUNT:
        raise ValueError(f"寄存器数量应为 1–{MAX_READ_COUNT}")
    if not 0 <= start <= 0xFFFF or start + count > 0x10000:
        raise ValueError("寄存器地址应为 0–65535（0 基协议地址）")
    return with_crc(bytes([slave, func]) + start.to_bytes(2, "big") + count.to_bytes(2, "big"))


def register_ref(func: int, address: int) -> str:
    """协议地址（0 基）对应的习惯编号：03H → 4xxxx，04H → 3xxxx（超过 9999 用 6 位写法）。"""
    prefix = "4" if func == 0x03 else "3"
    number = address + 1
    return f"{prefix}{number:04d}" if number <= 9999 else f"{prefix}{number:05d}"


@dataclass(frozen=True)
class MbFrame:
    slave: int
    func: int          # 线路上的功能码，异常应答带 80H
    data: bytes        # 功能码之后、CRC 之前
    raw: bytes

    @property
    def is_exception(self) -> bool:
        return bool(self.func & 0x80)

    @property
    def base_func(self) -> int:
        return self.func & 0x7F

    @property
    def exception_code(self) -> int | None:
        return self.data[0] if self.is_exception and self.data else None

    @property
    def registers(self) -> bytes:
        """正常应答的寄存器数据（去掉字节数）。"""
        return b"" if self.is_exception else self.data[1:]


class MbParseStatus(Enum):
    OK = "完整有效帧"
    INCOMPLETE = "不完整"
    CRC_ERROR = "CRC 校验错误"
    NO_FRAME = "未找到帧头"


@dataclass(frozen=True)
class MbParseResult:
    status: MbParseStatus
    frame: MbFrame | None = None
    consumed: int = 0
    skipped: int = 0          # 有效帧前被跳过的杂散字节数
    detail: str = ""


def _needed(buf: bytes, off: int, func: int) -> int | None:
    """若 off 处像一个应答帧头，返回该帧总长度；长度暂时无法确定返回 0；不像帧头返回 None。"""
    if off + 1 >= len(buf):
        return 0 if off < len(buf) else None
    code = buf[off + 1]
    if code == func | 0x80:
        return 5
    if code != func:
        return None
    if off + 2 >= len(buf):
        return 0
    n = buf[off + 2]
    if n % 2 or n == 0 or n > 2 * MAX_READ_COUNT:
        return None
    return 5 + n


def parse_response(buf: bytes, func: int) -> MbParseResult:
    """在接收缓冲区中找对 func 请求的应答帧（任何站号都接受，站号由会话层校验）。

    允许有效帧前有杂散字节。找不到时：若开头像未收完的帧 → INCOMPLETE；
    若有长度已够但 CRC 不对的候选 → CRC_ERROR；否则 NO_FRAME。
    """
    crc_detail = ""
    incomplete_at_start = False
    for off in range(len(buf)):
        need = _needed(buf, off, func)
        if need is None:
            continue
        if need == 0 or len(buf) - off < need:
            if off == 0:
                incomplete_at_start = True
            continue
        cand = bytes(buf[off:off + need])
        got = int.from_bytes(cand[-2:], "little")
        calc = crc16(cand[:-2])
        if got == calc:
            frame = MbFrame(cand[0], cand[1], cand[2:-2], cand)
            return MbParseResult(MbParseStatus.OK, frame, off + need, off)
        if not crc_detail:
            crc_detail = f"CRC 计算 {calc & 0xFF:02X} {calc >> 8:02X}，收到 {cand[-2]:02X} {cand[-1]:02X}"
    if incomplete_at_start:
        return MbParseResult(MbParseStatus.INCOMPLETE, detail="帧未收完")
    if crc_detail:
        return MbParseResult(MbParseStatus.CRC_ERROR, detail=crc_detail)
    return MbParseResult(MbParseStatus.NO_FRAME, detail=f"没有找到功能码 {func:02X}H 的应答帧")


@dataclass(frozen=True)
class MbRequest:
    slave: int
    func: int
    start: int
    count: int
    raw: bytes


def parse_request(raw: bytes) -> MbRequest | None:
    """解析 8 字节读请求（日志注释与模拟从站用）；不是合法读请求返回 None。"""
    if len(raw) != 8 or crc16(raw[:6]) != int.from_bytes(raw[6:], "little"):
        return None
    return MbRequest(raw[0], raw[1], int.from_bytes(raw[2:4], "big"), int.from_bytes(raw[4:6], "big"),
                     bytes(raw))
