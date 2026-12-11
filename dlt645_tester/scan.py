"""Modbus 扫描（扩展计划 阶段 4）：已知通讯参数扫站号；已知站号扫波特率×格式。

探测请求用界面上当前的功能码和地址，读 1 个寄存器。收到目标站号的有效帧（正常或异常应答）说明
该站号存在：异常应答只表示这个地址/功能码不被支持，设备本身在线。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable

from .session import Outcome, StopRequested
from .session_modbus import ModbusSession
from .transport.base import FORMATS, SerialFormat

__all__ = ["SCAN_TIMEOUT_S", "SCAN_BAUDS", "SCAN_FORMATS", "ScanHit", "scan_slaves", "scan_comm"]

SCAN_TIMEOUT_S = 0.3            # 扫描时每次探测的应答超时上限（常规电表应答在 100ms 内）
SCAN_BAUDS = (9600, 19200, 4800, 2400, 38400, 1200)
SCAN_FORMATS: tuple[SerialFormat, ...] = tuple(sorted(FORMATS, key=lambda f: str(f) != "8N1"))


@dataclass(frozen=True)
class ScanHit:
    slave: int
    baud: int
    fmt: str
    outcome: Outcome
    detail: str


class _ScanTimeout:
    """扫描期间临时缩短超时、不重试；结束（含停止、断开）时恢复。"""

    def __init__(self, mb: ModbusSession):
        self.settings = mb.settings
        self.saved = (mb.settings.timeout_s, mb.settings.retries)

    def __enter__(self):
        self.settings.timeout_s = min(self.saved[0], SCAN_TIMEOUT_S)
        self.settings.retries = 0
        return self

    def __exit__(self, *exc):
        self.settings.timeout_s, self.settings.retries = self.saved
        return False


def _probe(mb: ModbusSession, slave: int, func: int, address: int) -> ScanHit | None:
    r = mb.read_registers(slave, func, address, 1, retries=0)
    if r.outcome not in (Outcome.OK, Outcome.ABNORMAL):
        return None
    t = mb.transport
    if r.outcome is Outcome.OK:
        detail = "正常应答"
    else:
        detail = f"异常应答（设备在线，但{r.hint.split('：', 1)[-1]}）"
    return ScanHit(slave, t.baudrate, str(t.serial_format), r.outcome, detail)


def scan_slaves(mb: ModbusSession, first: int, last: int, func: int, address: int,
                on_hit: Callable[[ScanHit], None], stop_event: threading.Event,
                stop_at_first: bool = False) -> list[ScanHit]:
    """用当前波特率和格式依次探测站号 first..last。总线上可能有多块表，缺省扫完全部。"""
    if not 1 <= first <= last <= 247:
        raise ValueError("站号范围应在 1–247 之间且起始不大于结束")
    t = mb.transport
    mb.info(f"扫描站号 {first}–{last}（{t.baudrate} {t.serial_format}，功能码 {func:02X}H 地址 {address}，"
            f"每站超时 {int(min(mb.settings.timeout_s, SCAN_TIMEOUT_S) * 1000)}ms）")
    hits: list[ScanHit] = []
    with _ScanTimeout(mb):
        for slave in range(first, last + 1):
            if stop_event.is_set():
                raise StopRequested()
            hit = _probe(mb, slave, func, address)
            if hit:
                hits.append(hit)
                on_hit(hit)
                mb.info(f"✔ 发现设备：站号 {hit.slave}（{hit.detail}）")
                if stop_at_first:
                    break
    mb.info(f"扫描结束：共发现 {len(hits)} 台设备")
    return hits


def scan_comm(mb: ModbusSession, slave: int, func: int, address: int, on_hit: Callable[[ScanHit], None],
              stop_event: threading.Event) -> ScanHit | None:
    """已知站号，依次试各波特率×格式；第一个收到有效帧的组合即停并保持，全部失败则恢复原设置。"""
    t = mb.transport
    original = (t.baudrate, t.serial_format)
    total = len(SCAN_BAUDS) * len(SCAN_FORMATS)
    mb.info(f"扫描通讯参数：站号 {slave}，{len(SCAN_BAUDS)} 种波特率 × {len(SCAN_FORMATS)} 种格式，共 {total} 种组合")
    found: ScanHit | None = None
    try:
        with _ScanTimeout(mb):
            for baud in SCAN_BAUDS:
                for fmt in SCAN_FORMATS:
                    if stop_event.is_set():
                        raise StopRequested()
                    t.set_baudrate(baud)
                    t.set_format(fmt)
                    mb.info(f"试 {baud} {fmt}")
                    found = _probe(mb, slave, func, address)
                    if found:
                        on_hit(found)
                        mb.info(f"✔ {baud} {fmt} 收到有效应答（{found.detail}），已切换")
                        return found
    finally:
        if found is None:
            t.set_baudrate(original[0])
            t.set_format(original[1])
            mb.info(f"未找到可通讯的组合，已恢复 {original[0]} {original[1]}")
    return None
