"""会话层：发请求、收应答、超时重试、回显、读后续帧、诊断分类（设计 §5.2–§5.6）。

TransportError 不在这里捕获，交给调用者处理（串口被拔出等）。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Callable

from .protocol.annotate import Segment, annotate
from .protocol.catalog import DataItem, find_item, format_di
from .protocol.codes import Version, explain_control, explain_err
from .protocol.decode import Decoded, decode_value
from .protocol.frame import (
    MAX_DATA_LEN, PREAMBLE, WILDCARD_ADDRESS, Frame, ParseStatus, build_read_1997, build_read_2007,
    build_read_address_2007, build_read_follow_2007, decode_address, hexs, parse_frame,
)
from .transport.base import Transport

__all__ = [
    "StopRequested", "Outcome", "VALID_FRAME_OUTCOMES", "RETRYABLE", "HINTS", "LogEntry", "Settings", "ReadResult",
    "SessionBase", "Session",
]


READ_SLICE_S = 0.05   # 每次读取最多等待的时间片，便于及时响应「停止」


class StopRequested(Exception):
    """用户按了停止（或关闭窗口），中止当前操作。"""


class Outcome(Enum):
    OK = "正常应答"
    ABNORMAL = "异常应答"
    ADDRESS_MISMATCH = "应答地址不符"
    NO_RESPONSE = "无任何字节"
    ECHO_ONLY = "仅收到回显"
    INVALID = "有字节但非有效帧"
    INCOMPLETE = "不完整帧"


VALID_FRAME_OUTCOMES = {Outcome.OK, Outcome.ABNORMAL, Outcome.ADDRESS_MISMATCH}
RETRYABLE = {Outcome.NO_RESPONSE, Outcome.ECHO_ONLY, Outcome.INVALID, Outcome.INCOMPLETE}

HINTS: dict[Outcome, str] = {
    Outcome.OK: "通过",
    Outcome.ABNORMAL: "表支持本协议，但不支持此数据项",
    Outcome.NO_RESPONSE: "未收到任何回应：检查 485 A/B 是否接反或断线、表号是否正确、波特率是否正确、电表是否上电",
    Outcome.INVALID: "收到数据但无法解析：可能波特率或校验位不对、线路干扰，或多块表同时应答（使用通配地址时）",
    Outcome.INCOMPLETE: "应答中途中断：线路接触不良或干扰",
    Outcome.ADDRESS_MISMATCH: "有其他表应答，或表号输错",
    Outcome.ECHO_ONLY: "只收到自己发出的字节：转换器回显正常，但电表无回应（按\"无任何字节\"排查）",
}


@dataclass(frozen=True)
class LogEntry:
    time: datetime
    kind: str          # "tx" | "rx" | "abnormal" | "error" | "echo" | "info"
    summary: str
    raw: bytes = b""
    segments: tuple[Segment, ...] = ()
    note: str = ""


@dataclass
class Settings:
    timeout_s: float = 1.0
    inter_byte_s: float = 0.5
    retries: int = 1


@dataclass(frozen=True)
class ReadResult:
    outcome: Outcome
    decoded: Decoded | None
    payload: bytes
    err: int | None
    address: str | None
    hint: str
    elapsed_ms: int | None


@dataclass(frozen=True)
class _Exchange:
    outcome: Outcome
    frame: Frame | None
    elapsed_ms: int | None


def _raw_decoder(payload: bytes) -> Decoded:
    text = f"原始数据 {hexs(payload)}" if payload else "（无数据）"
    return Decoded(text, None, True, "未收录的数据项")


class SessionBase:
    """各协议会话共用：日志、停止检查、设置。"""

    def __init__(self, transport: Transport, on_log: Callable[[LogEntry], None],
                 settings: Settings | None = None, stop_event: threading.Event | None = None):
        self.transport = transport
        self.on_log = on_log
        self.settings = settings or Settings()
        self.stop_event = stop_event or threading.Event()

    # --- 日志 ---
    def _log(self, kind: str, summary: str, raw: bytes = b"", segments=(), note: str = "") -> None:
        self.on_log(LogEntry(datetime.now(), kind, summary, bytes(raw), tuple(segments), note))

    def info(self, text: str) -> None:
        self._log("info", text)

    def _check_stop(self) -> None:
        if self.stop_event.is_set():
            self._log("info", "■ 已停止（用户操作）")
            raise StopRequested()

    def _char_time_s(self) -> float:
        return self.transport.serial_format.bits_per_char / max(self.transport.baudrate, 1)


class Session(SessionBase):
    """DL/T 645 会话。"""

    # --- 单次收发 ---
    def _exchange(self, request: bytes, version: Version, label: str, expect_address: str | None,
                  retries: int | None, name: str, prefix: str,
                  ok_text: Callable[[Frame], str]) -> _Exchange:
        retries = self.settings.retries if retries is None else retries
        req_frame = parse_frame(request).frame
        req_segments = annotate(req_frame, version)
        result = _Exchange(Outcome.NO_RESPONSE, None, None)
        for attempt in range(retries + 1):
            self._check_stop()
            self.transport.reset_input()
            self.transport.write(request)
            t_write = time.monotonic()
            suffix = f"（重试 {attempt}）" if attempt else ""
            self._log("tx", f"→ 发送  {label}{suffix}", request, req_segments)
            result = self._receive(req_frame, version, expect_address, name, prefix, ok_text, t_write)
            if result.outcome not in RETRYABLE:
                break
        return result

    def _receive(self, req_frame: Frame, version: Version, expect_address: str | None,
                 name: str, prefix: str, ok_text: Callable[[Frame], str], t_write: float) -> _Exchange:
        settings = self.settings
        buf = bytearray()
        last: float | None = None
        t0 = t_write
        hard_deadline = t0 + self._max_wait_s()
        echo_seen = False
        while True:
            # 先解析已收到的字节（回显和应答可能在同一次读取中到达），再决定是否继续读
            if buf:
                parsed = parse_frame(bytes(buf))
                if parsed.status is ParseStatus.OK:
                    raw = bytes(buf[:parsed.consumed])
                    if parsed.frame.raw == req_frame.raw:
                        self._log("echo", "转换器回显（非电表应答）", raw, annotate(parsed.frame, version))
                        echo_seen = True
                        del buf[:parsed.consumed]
                        t0, last = time.monotonic(), None
                        hard_deadline = t0 + self._max_wait_s()
                        continue
                    elapsed = int((time.monotonic() - t_write) * 1000)
                    return self._classify(parsed.frame, raw, req_frame, version, expect_address,
                                          name, prefix, ok_text, elapsed)
                if parsed.status in (ParseStatus.CHECKSUM_ERROR, ParseStatus.BAD_STRUCTURE):
                    self._log("error", f"✕ 接收原始字节 {len(buf)} 个，无法解析：{parsed.detail}", buf)
                    return _Exchange(Outcome.INVALID, None, None)
            self._check_stop()
            now = time.monotonic()
            deadline = last + settings.inter_byte_s if last is not None else t0 + settings.timeout_s
            if now >= deadline or now >= hard_deadline:
                # 判超时前再取一次已到达的字节：发送后写日志等操作可能占满了等待时间，
                # 此时应答其实已在缓冲区里，不能误报「未收到任何字节」
                chunk = self.transport.read(0)
                if chunk and now < hard_deadline:
                    buf += chunk
                    last = time.monotonic()
                    continue
                buf += chunk
                break
            chunk = self.transport.read(min(deadline - now, READ_SLICE_S))
            if chunk:
                buf += chunk
                last = time.monotonic()

        if buf:
            parsed = parse_frame(bytes(buf))
            if parsed.status is ParseStatus.INCOMPLETE:
                inter_ms = int(settings.inter_byte_s * 1000)
                self._log("error", f"✕ 接收原始字节 {len(buf)} 个，帧不完整（字节间隔超过 {inter_ms}ms）", buf)
                return _Exchange(Outcome.INCOMPLETE, None, None)
            self._log("error", f"✕ 接收原始字节 {len(buf)} 个，无法解析：{parsed.detail}", buf)
            return _Exchange(Outcome.INVALID, None, None)
        if echo_seen:
            self._log("error", "✕ 只收到转换器回显，电表无应答")
            return _Exchange(Outcome.ECHO_ONLY, None, None)
        self._log("error", f"✕ 超时 {int(settings.timeout_s * 1000)}ms 未收到任何字节")
        return _Exchange(Outcome.NO_RESPONSE, None, None)

    def _classify(self, frame: Frame, raw: bytes, req_frame: Frame, version: Version,
                  expect_address: str | None, name: str, prefix: str,
                  ok_text: Callable[[Frame], str], elapsed: int) -> _Exchange:
        info = explain_control(frame.control, version)
        req_func = req_frame.control & 0x1F
        segments = annotate(frame, version, expect_address)
        head = f"← 接收  {elapsed}ms  "
        if not info.from_slave or info.func != req_func:
            detail = f"应答控制码 {frame.control:02X}H 与请求不匹配"
            self._log("error", f"✕ 接收原始字节 {len(raw)} 个，无法解析：{detail}", raw, segments)
            return _Exchange(Outcome.INVALID, frame, elapsed)
        if (expect_address not in (None, WILDCARD_ADDRESS)) and frame.address != expect_address:
            text = f"{prefix}应答地址不符：收到 {frame.address}，请求 {expect_address}"
            self._log("abnormal", head + text, raw, segments)
            return _Exchange(Outcome.ADDRESS_MISMATCH, frame, elapsed)
        if info.abnormal:
            err = frame.data[0] if frame.data else 0
            texts = "、".join(t for _, t in explain_err(err)) or "未置错误位"
            text = f"{prefix}异常应答「{name}」：{texts}"
            if err & 0x02:
                text += "（表不支持此项）"
            self._log("abnormal", head + text, raw, segments)
            return _Exchange(Outcome.ABNORMAL, frame, elapsed)
        problem = self._content_problem(frame, req_frame, version)
        if problem:
            self._log("error", f"✕ {problem}", raw, segments)
            return _Exchange(Outcome.INVALID, frame, elapsed)
        self._log("rx", head + ok_text(frame), raw, segments)
        return _Exchange(Outcome.OK, frame, elapsed)

    @staticmethod
    def _content_problem(frame: Frame, req_frame: Frame, version: Version) -> str:
        """正常应答的内容校验：数据标识须与请求一致；读通信地址须为 6 字节 BCD。"""
        func = req_frame.control & 0x1F
        if version is Version.V2007 and func == 0x13:
            address = decode_address(frame.data) if len(frame.data) == 6 else ""
            if not address.isdigit():
                got = hexs(frame.data) or "无数据"
                return f"读通信地址应答应为 6 字节 BCD 地址，收到 {got}"
            return ""
        di_len = 4 if version is Version.V2007 else 2
        if len(frame.data) < di_len:
            return "应答数据过短，缺少数据标识"
        if frame.data[:di_len] != req_frame.data[:di_len]:
            got = format_di(int.from_bytes(frame.data[:di_len], "little"), version)
            want = format_di(int.from_bytes(req_frame.data[:di_len], "little"), version)
            return f"应答数据标识 {got} 与请求 {want} 不符（可能是迟到的应答或总线上其他设备在抄表）"
        return ""

    def _max_wait_s(self) -> float:
        """单次接收的总上限：超时 + 收完一帧最长数据的时间 + 一个字节间隔（防止噪声不断时无限等待）。"""
        frame_bytes = len(PREAMBLE) + 12 + MAX_DATA_LEN
        return (self.settings.timeout_s + frame_bytes * self._char_time_s()
                + self.settings.inter_byte_s)

    @staticmethod
    def _result(ex: _Exchange, decoded: Decoded | None = None, payload: bytes = b"",
                address: str | None = None) -> ReadResult:
        err = None
        if ex.outcome is Outcome.ABNORMAL and ex.frame is not None and ex.frame.data:
            err = ex.frame.data[0]
        if address is None and ex.frame is not None:
            address = ex.frame.address
        return ReadResult(ex.outcome, decoded, payload, err, address, HINTS[ex.outcome], ex.elapsed_ms)

    # --- 读数据（含后续帧） ---
    def _read_2007(self, address: str, di: int, name: str,
                   decoder: Callable[[bytes], Decoded], retries: int | None) -> ReadResult:
        v = Version.V2007

        def first_text(frame: Frame) -> str:
            if explain_control(frame.control, v).has_follow:
                return f"正常应答「{name}」（有后续帧，继续读取）"
            return f"正常应答「{name}」= {decoder(frame.data[4:]).text}"

        ex = self._exchange(build_read_2007(address, di), v, f"读数据「{name}」 表号 {address}",
                            address, retries, name, "", first_text)
        if ex.outcome is not Outcome.OK:
            return self._result(ex)
        payload = ex.frame.data[4:]
        seq = 0
        while explain_control(ex.frame.control, v).has_follow:
            seq += 1
            if seq > 255:
                self._log("error", "✕ 后续帧超过 255 帧，停止读取")
                return self._result(_Exchange(Outcome.INVALID, ex.frame, ex.elapsed_ms))

            def follow_text(frame: Frame, seq=seq, acc=payload) -> str:
                if explain_control(frame.control, v).has_follow:
                    return f"正常应答「{name}」后续帧 {seq}（还有后续帧，继续读取）"
                full = acc + frame.data[4:-1]
                return f"正常应答「{name}」后续帧 {seq}（最后一帧）= {decoder(full).text}"

            ex = self._exchange(build_read_follow_2007(address, di, seq), v,
                                f"读后续数据「{name}」 帧序号 {seq}", address, retries, name, "",
                                follow_text)
            if ex.outcome is not Outcome.OK:
                return self._result(ex)
            got_seq = ex.frame.data[-1] if ex.frame.data else None
            if got_seq != seq:
                self._log("error", f"✕ 帧序号不符：请求 {seq}，应答 {got_seq}")
                return self._result(_Exchange(Outcome.INVALID, ex.frame, ex.elapsed_ms))
            payload += ex.frame.data[4:-1]
        return self._result(ex, decoder(payload), payload)

    def read_item(self, address: str, item: DataItem, retries: int | None = None) -> ReadResult:
        return self._read_2007(address, item.di, item.name,
                               lambda payload: decode_value(item, payload), retries)

    def read_di(self, address: str, di: int) -> ReadResult:
        item = find_item(di)
        if item is not None:
            return self.read_item(address, item)
        return self._read_2007(address, di, format_di(di), _raw_decoder, None)

    def read_address(self, retries: int | None = None) -> ReadResult:
        def ok_text(frame: Frame) -> str:
            return f"正常应答 读通信地址 = {decode_address(frame.data[:6])}"

        ex = self._exchange(build_read_address_2007(), Version.V2007, "读通信地址（通配地址）",
                            WILDCARD_ADDRESS, retries, "读通信地址", "", ok_text)
        if ex.outcome is not Outcome.OK:
            return self._result(ex)
        address = decode_address(ex.frame.data[:6])
        decoded = Decoded(address, address, True, "")
        return self._result(ex, decoded, ex.frame.data, address)

    def read_1997(self, address: str, item: DataItem, retries: int | None = None) -> ReadResult:
        prefix = "[1997 试探] "

        def ok_text(frame: Frame) -> str:
            return f"{prefix}正常应答「{item.name}」= {decode_value(item, frame.data[2:]).text}"

        ex = self._exchange(build_read_1997(address, item.di), Version.V1997,
                            f"{prefix}读数据「{item.name}」 表号 {address}",
                            address, retries, item.name, prefix, ok_text)
        if ex.outcome is not Outcome.OK:
            return self._result(ex)
        payload = ex.frame.data[2:]
        return self._result(ex, decode_value(item, payload), payload)
