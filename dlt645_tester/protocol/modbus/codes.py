"""Modbus 异常码中文解释（Modbus Application Protocol V1.1b3 第 7 章）。"""
from __future__ import annotations

__all__ = ["EXCEPTION_TEXTS", "explain_exception"]

EXCEPTION_TEXTS: dict[int, str] = {
    0x01: "非法功能：设备不支持此功能码（03/04 换一个试试）",
    0x02: "非法数据地址：寄存器地址不存在（检查地址及是否需要 ±1 偏移）",
    0x03: "非法数据值：寄存器数量或数据不被接受",
    0x04: "从站设备故障",
    0x05: "确认：请求已接收，处理需要较长时间",
    0x06: "从站设备忙",
    0x08: "存储奇偶性差错",
    0x0A: "网关路径不可用",
    0x0B: "网关目标设备无响应",
}


def explain_exception(code: int) -> str:
    return EXCEPTION_TEXTS.get(code, f"未定义的异常码 {code:02X}H")
