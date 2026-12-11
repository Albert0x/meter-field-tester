"""一键检查、1997 识别试探、试波特率，以及检查结论（设计 §5.5–§5.7）。"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from .protocol.catalog import ADDRESS_ITEM, CHECK_ITEMS, PROBE_1997, DataItem
from .protocol.codes import explain_err
from .protocol.decode import Decoded
from .protocol.frame import WILDCARD_ADDRESS
from .session import VALID_FRAME_OUTCOMES, Outcome, ReadResult, Session, StopRequested

__all__ = [
    "RowStatus", "CheckRow", "Verdict", "CheckSummary", "ProbeResult", "NO_REPLY_SKIP_AFTER",
    "BAUD_SCAN", "initial_rows", "run_check", "probe_1997", "scan_baud",
]

NO_REPLY_SKIP_AFTER = 3
BAUD_SCAN = (1200, 2400, 4800, 9600)
NO_REPLY = {Outcome.NO_RESPONSE, Outcome.ECHO_ONLY}

MSG_NO_RESPONSE = ("电表无应答：检查 485 A/B 是否接反或断线、表号是否正确、波特率是否正确、电表是否上电；"
                   "也可能是非 645 协议的表（如 Modbus）。可点击「试波特率」。")


class RowStatus(Enum):
    PASS = "✓"
    UNSUPPORTED = "不支持"
    FAIL = "✕"
    WARN = "地址不符"
    SKIPPED = "未执行"
    INFO = "手动输入"
    PROBE_YES = "已应答（1997 表）"
    PROBE_NO = "无应答"
    NOTICE = "注意"
    TIP = "提示"
    FOUND = "发现设备"


@dataclass(frozen=True)
class CheckRow:
    key: str
    group: str
    name: str
    value: str
    status: RowStatus
    detail: str = ""


class Verdict(Enum):
    OK_2007 = "OK_2007"
    ONLY_1997 = "ONLY_1997"
    NO_RESPONSE = "NO_RESPONSE"
    BAD_COMM = "BAD_COMM"
    ADDRESS_FAILED = "ADDRESS_FAILED"
    STOPPED = "STOPPED"


@dataclass(frozen=True)
class CheckSummary:
    verdict: Verdict
    message: str
    passed: int
    unsupported: int
    failed: int
    address: str | None


@dataclass(frozen=True)
class ProbeResult:
    baud: int | None
    decoded: Decoded | None


def _address_row(value: str, status: RowStatus, detail: str = "") -> CheckRow:
    return CheckRow("address", "表信息", "通信地址", value, status, detail)


def _probe_row(probe: ProbeResult | None) -> CheckRow:
    if probe is None:
        return CheckRow("probe1997", "协议试探", "1997 协议试探", "—", RowStatus.SKIPPED)
    if probe.baud is None:
        return CheckRow("probe1997", "协议试探", "1997 协议试探", "—", RowStatus.PROBE_NO)
    value = probe.decoded.text if probe.decoded else "—"
    return CheckRow("probe1997", "协议试探", "1997 协议试探", value, RowStatus.PROBE_YES,
                    f"波特率 {probe.baud}")


def _skipped(item: DataItem) -> CheckRow:
    return CheckRow(f"{item.di:08X}", item.group, item.name, "—", RowStatus.SKIPPED)


def _item_row(item: DataItem, r: ReadResult) -> CheckRow:
    key = f"{item.di:08X}"
    if r.outcome is Outcome.OK:
        return CheckRow(key, item.group, item.name, r.decoded.text, RowStatus.PASS)
    if r.outcome is Outcome.ABNORMAL:
        detail = "、".join(t for _, t in explain_err(r.err or 0)) or r.hint
        return CheckRow(key, item.group, item.name, "—", RowStatus.UNSUPPORTED, detail)
    if r.outcome is Outcome.ADDRESS_MISMATCH:
        return CheckRow(key, item.group, item.name, "—", RowStatus.WARN,
                        f"{r.hint}（应答地址 {r.address}）")
    return CheckRow(key, item.group, item.name, "—", RowStatus.FAIL, r.hint)


def initial_rows() -> list[CheckRow]:
    return [_address_row("—", RowStatus.SKIPPED), *(_skipped(i) for i in CHECK_ITEMS), _probe_row(None)]


def probe_1997(session: Session, address: str | None) -> ProbeResult:
    session.info("[1997 试探] 2007 无应答，尝试用 DL/T 645-1997 读数据")
    if address is None:
        session.info("[1997 试探] 使用通配地址 AA…AA，并非所有 1997 表支持")
    transport = session.transport
    original = transport.baudrate
    target = address or WILDCARD_ADDRESS
    try:
        for baud in dict.fromkeys([original, 1200, 2400]):
            transport.set_baudrate(baud)
            session.info(f"[1997 试探] 波特率 {baud} bps")
            r = session.read_1997(target, PROBE_1997, retries=0)
            if r.outcome in VALID_FRAME_OUTCOMES:
                return ProbeResult(baud, r.decoded)
        return ProbeResult(None, None)
    finally:
        transport.set_baudrate(original)


def scan_baud(session: Session, address: str | None) -> int | None:
    transport = session.transport
    original = transport.baudrate
    try:
        for baud in BAUD_SCAN:
            transport.set_baudrate(baud)
            session.info(f"试波特率：{baud} bps")
            if address:
                r = session.read_item(address, ADDRESS_ITEM, retries=0)
            else:
                r = session.read_address(retries=0)
            if r.outcome in VALID_FRAME_OUTCOMES:
                session.info(f"波特率 {baud} 收到有效应答，已切换")
                return baud
    except StopRequested:
        transport.set_baudrate(original)
        session.info(f"已停止试波特率，已恢复 {original}")
        raise
    transport.set_baudrate(original)
    session.info(f"所有波特率均无有效应答，已恢复 {original}")
    return None


def _counts(statuses: list[RowStatus]) -> tuple[int, int, int, str]:
    passed = statuses.count(RowStatus.PASS)
    unsupported = statuses.count(RowStatus.UNSUPPORTED)
    failed = statuses.count(RowStatus.FAIL) + statuses.count(RowStatus.WARN)
    return passed, unsupported, failed, f"（成功 {passed} 项 / 不支持 {unsupported} 项 / 失败 {failed} 项）"


def run_check(session: Session, address: str | None, on_row: Callable[[CheckRow], None],
              stop_event: threading.Event) -> CheckSummary:
    reported: set[str] = set()
    statuses: list[RowStatus] = []
    state = {"address": address}

    def emit(row: CheckRow) -> None:
        reported.add(row.key)
        on_row(row)

    try:
        return _run_check(session, address, emit, stop_event, statuses, state)
    except StopRequested:
        # 停止可能发生在读表号、逐项读取或 1997 试探的任意时刻：未读的项一律标「未执行」
        for item in CHECK_ITEMS:
            if f"{item.di:08X}" not in reported:
                on_row(_skipped(item))
        passed, unsupported, failed, counts = _counts(statuses)
        return CheckSummary(Verdict.STOPPED, f"已停止{counts}", passed, unsupported, failed,
                            state["address"])


def _run_check(session: Session, address: str | None, on_row: Callable[[CheckRow], None],
               stop_event: threading.Event, statuses: list[RowStatus], state: dict) -> CheckSummary:
    if address is None:
        r = session.read_address()
        if r.outcome is not Outcome.OK:
            on_row(_address_row("—", RowStatus.FAIL, r.hint))
            message = ("自动读表号失败：多表总线请手动输入表号。" + r.hint
                       + "（注意：读通信地址出错时电表按规定不应答）")
            if r.outcome in NO_REPLY:
                probe = probe_1997(session, None)
                on_row(_probe_row(probe))
                message += (f"；1997 试探：该表应答 DL/T 645-1997（波特率 {probe.baud}）"
                            if probe.baud else "；1997 试探：无应答")
            return CheckSummary(Verdict.ADDRESS_FAILED, message, 0, 0, 0, None)
        address = state["address"] = r.address
        on_row(_address_row(address, RowStatus.PASS))
    else:
        on_row(_address_row(address, RowStatus.INFO))

    results: list[ReadResult] = []
    for idx, item in enumerate(CHECK_ITEMS):
        if stop_event.is_set():
            raise StopRequested()
        if idx == NO_REPLY_SKIP_AFTER and all(r.outcome in NO_REPLY for r in results):
            for rest in CHECK_ITEMS[idx:]:
                on_row(_skipped(rest))
            break
        r = session.read_item(address, item)
        row = _item_row(item, r)
        on_row(row)
        results.append(r)
        statuses.append(row.status)

    passed, unsupported, failed, counts = _counts(statuses)

    def summary(verdict: Verdict, message: str) -> CheckSummary:
        return CheckSummary(verdict, message, passed, unsupported, failed, address)

    if passed + unsupported > 0:
        return summary(Verdict.OK_2007, f"通信正常，电表支持 DL/T 645-2007{counts}")
    if results and all(r.outcome in NO_REPLY for r in results):
        probe = probe_1997(session, address)
        on_row(_probe_row(probe))
        if probe.baud:
            return summary(Verdict.ONLY_1997,
                           "该表应答 DL/T 645-1997，不支持 DL/T 645-2007；485 通信线正常"
                           f"（1997 应答波特率 {probe.baud}）")
        return summary(Verdict.NO_RESPONSE, MSG_NO_RESPONSE)
    first = next(r for r in results if r.outcome not in NO_REPLY)
    return summary(Verdict.BAD_COMM, f"收到数据但无法正确通信：{first.hint}")
