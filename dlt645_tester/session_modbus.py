"""Modbus RTU 会话：发请求、收应答、超时重试、回显、诊断分类。

与 645 会话共用 Outcome / ReadResult / LogEntry，界面和日志不必区分协议。
TransportError 不在这里捕获，交给调用者处理（串口被拔出等）。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from .protocol.decode import Decoded
from .protocol.frame import hexs
from .protocol.modbus.annotate import annotate_request, annotate_response
from .protocol.modbus.codes import explain_exception
from .protocol.modbus.decode import ModbusPoint, decode_point, describe_registers
from .protocol.modbus.frame import (
    FUNC_NAMES, MAX_READ_COUNT, MbFrame, MbParseStatus, build_read, parse_response, register_ref,
)
from .session import READ_SLICE_S, RETRYABLE, Outcome, ReadResult, SessionBase

__all__ = ["MB_HINTS", "ModbusSession"]

MB_HINTS: dict[Outcome, str] = {
    Outcome.OK: "通过",
    Outcome.ABNORMAL: "设备支持 Modbus，但拒绝了此请求（见异常码）",
    Outcome.NO_RESPONSE: "未收到任何回应：检查 485 A/B 是否接反或断线、站号是否正确、"
                         "波特率和校验位是否与表一致、电表是否上电",
    Outcome.INVALID: "收到数据但无法解析：可能波特率或校验位不对、线路干扰，或总线上有其他主站",
    Outcome.INCOMPLETE: "应答中途中断：线路接触不良或干扰",
    Outcome.ADDRESS_MISMATCH: "应答站号与请求不符：总线上有其他设备应答，或站号设错",
    Outcome.ECHO_ONLY: "只收到自己发出的字节：转换器回显正常，但电表无回应（按\"无任何字节\"排查）",
}


@dataclass(frozen=True)
class _MbExchange:
    outcome: Outcome
    frame: MbFrame | None
    elapsed_ms: int | None


class ModbusSession(SessionBase):
    # --- 单次收发 ---
    def _exchange(self, slave: int, func: int, start: int, count: int, label: str,
                  ok_text: Callable[[MbFrame], str], retries: int | None) -> _MbExchange:
        retries = self.settings.retries if retries is None else retries
        request = build_read(slave, func, start, count)
        req_segments = annotate_request(request)
        result = _MbExchange(Outcome.NO_RESPONSE, None, None)
        for attempt in range(retries + 1):
            self._check_stop()
            self.transport.reset_input()
            self.transport.write(request)
            t_write = time.monotonic()
            suffix = f"（重试 {attempt}）" if attempt else ""
            self._log("tx", f"→ 发送  {label}{suffix}", request, req_segments)
            result = self._receive(request, slave, func, start, count, ok_text, t_write)
            if result.outcome not in RETRYABLE:
                break
        return result

    def _receive(self, request: bytes, slave: int, func: int, start: int, count: int,
                 ok_text: Callable[[MbFrame], str], t_write: float) -> _MbExchange:
        settings = self.settings
        buf = bytearray()
        last: float | None = None
        t0 = t_write
        hard_deadline = t0 + self._max_wait_s()
        echo_seen = False
        while True:
            if buf:
                if len(buf) >= len(request) and bytes(buf[:len(request)]) == request:
                    self._log("echo", "转换器回显（非电表应答）", request, annotate_request(request))
                    echo_seen = True
                    del buf[:len(request)]
                    t0, last = time.monotonic(), None
                    hard_deadline = t0 + self._max_wait_s()
                    continue
                partial_echo = len(buf) < len(request) and request.startswith(bytes(buf))
                if not partial_echo:
                    parsed = parse_response(bytes(buf), func)
                    if parsed.status is MbParseStatus.OK:
                        skipped = bytes(buf[:parsed.skipped])
                        raw = bytes(buf[:parsed.consumed])
                        elapsed = int((time.monotonic() - t_write) * 1000)
                        return self._classify(parsed.frame, raw, skipped, slave, start, count,
                                              ok_text, elapsed)
                    if parsed.status is MbParseStatus.CRC_ERROR:
                        self._log("error", f"✕ 接收原始字节 {len(buf)} 个，无法解析：{parsed.detail}", buf)
                        return _MbExchange(Outcome.INVALID, None, None)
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
            parsed = parse_response(bytes(buf), func)
            if parsed.status is MbParseStatus.INCOMPLETE:
                inter_ms = int(settings.inter_byte_s * 1000)
                self._log("error", f"✕ 接收原始字节 {len(buf)} 个，帧不完整（字节间隔超过 {inter_ms}ms）", buf)
                return _MbExchange(Outcome.INCOMPLETE, None, None)
            self._log("error", f"✕ 接收原始字节 {len(buf)} 个，无法解析：{parsed.detail}", buf)
            return _MbExchange(Outcome.INVALID, None, None)
        if echo_seen:
            self._log("error", "✕ 只收到转换器回显，电表无应答")
            return _MbExchange(Outcome.ECHO_ONLY, None, None)
        self._log("error", f"✕ 超时 {int(settings.timeout_s * 1000)}ms 未收到任何字节")
        return _MbExchange(Outcome.NO_RESPONSE, None, None)

    def _classify(self, frame: MbFrame, raw: bytes, skipped: bytes, slave: int, start: int, count: int,
                  ok_text: Callable[[MbFrame], str], elapsed: int) -> _MbExchange:
        segments = annotate_response(frame, slave, start, skipped)
        head = f"← 接收  {elapsed}ms  "
        if frame.slave != slave:
            self._log("abnormal", head + f"应答站号不符：收到 {frame.slave}，请求 {slave}", raw, segments)
            return _MbExchange(Outcome.ADDRESS_MISMATCH, frame, elapsed)
        if frame.is_exception:
            code = frame.exception_code or 0
            self._log("abnormal", head + f"异常应答 {code:02X}H：{explain_exception(code)}", raw, segments)
            return _MbExchange(Outcome.ABNORMAL, frame, elapsed)
        if frame.data[0] != count * 2:
            self._log("error", f"✕ 应答字节数 {frame.data[0]} 与请求的 {count} 个寄存器（{count * 2} 字节）不符",
                      raw, segments)
            return _MbExchange(Outcome.INVALID, frame, elapsed)
        self._log("rx", head + ok_text(frame), raw, segments)
        return _MbExchange(Outcome.OK, frame, elapsed)

    def _max_wait_s(self) -> float:
        """单次接收的总上限：超时 + 回显与最长应答的传输时间 + 一个字节间隔。"""
        frame_bytes = 8 + 5 + 2 * MAX_READ_COUNT
        return self.settings.timeout_s + frame_bytes * self._char_time_s() + self.settings.inter_byte_s

    @staticmethod
    def _result(ex: _MbExchange, decoded: Decoded | None = None) -> ReadResult:
        frame = ex.frame
        err = frame.exception_code if (ex.outcome is Outcome.ABNORMAL and frame) else None
        payload = frame.registers if (ex.outcome is Outcome.OK and frame) else b""
        address = str(frame.slave) if frame else None
        if decoded is not None and not decoded.ok:
            return ReadResult(Outcome.INVALID, decoded, payload, err, address, decoded.text, ex.elapsed_ms)
        hint = MB_HINTS[ex.outcome]
        if err is not None:
            hint = f"{hint}：{explain_exception(err)}"
        return ReadResult(ex.outcome, decoded, payload, err, address, hint, ex.elapsed_ms)

    # --- 对外接口 ---
    def read_registers(self, slave: int, func: int, start: int, count: int,
                       retries: int | None = None) -> ReadResult:
        """原始读取：结果显示每个寄存器的十六进制和十进制。"""
        ref = register_ref(func, start)
        label = f"{FUNC_NAMES[func]} 站号 {slave} 地址 {start}（{ref}）× {count}"

        def ok_text(frame: MbFrame) -> str:
            return f"正常应答 {describe_registers(start, frame.registers)}"

        ex = self._exchange(slave, func, start, count, label, ok_text, retries)
        if ex.outcome is not Outcome.OK:
            return self._result(ex)
        text = describe_registers(start, ex.frame.registers)
        return self._result(ex, Decoded(text, None, True, f"原始寄存器 {hexs(ex.frame.registers)}"))

    def read_point(self, slave: int, point: ModbusPoint, retries: int | None = None) -> ReadResult:
        """按点定义读取并解码（类型/字序/倍率）。"""
        ref = register_ref(point.func, point.address)
        label = f"读「{point.name}」 站号 {slave} 地址 {point.address}（{ref}） {point.dtype} {point.order}"
        decoded: Decoded | None = None

        def ok_text(frame: MbFrame) -> str:
            nonlocal decoded
            decoded = decode_point(point, frame.registers)
            if not decoded.ok:
                return f"收到应答，「{point.name}」解码失败：{decoded.text}"
            return f"正常应答「{point.name}」= {decoded.text}"

        ex = self._exchange(slave, point.func, point.address, point.count, label, ok_text, retries)
        return self._result(ex, decoded)
