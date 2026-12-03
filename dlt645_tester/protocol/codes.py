"""控制码与错误信息字的中文解释（规格书 5.2.3、附录 C）。

这里的功能码名称只用于解释收到的帧，不对应任何组帧函数。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

__all__ = ["Version", "ControlInfo", "explain_control", "describe_control", "explain_err"]


class Version(Enum):
    V2007 = "2007"
    V1997 = "1997"


FUNC_2007 = {
    0x08: "广播校时",
    0x11: "读数据",
    0x12: "读后续数据",
    0x13: "读通信地址",
    0x14: "写数据",
    0x15: "写通信地址",
    0x16: "冻结命令",
    0x17: "更改通信速率",
    0x18: "修改密码",
    0x19: "最大需量清零",
    0x1A: "电表清零",
    0x1B: "事件清零",
}
FUNC_1997 = {0x01: "读数据"}

ERR_BITS = {
    0: "其他错误",
    1: "无请求数据",
    2: "密码错/未授权",
    3: "通信速率不能更改",
    4: "年时区数超",
    5: "日时段数超",
    6: "费率数超",
    7: "保留",
}


@dataclass(frozen=True)
class ControlInfo:
    from_slave: bool
    abnormal: bool
    has_follow: bool
    func: int
    func_name: str


def explain_control(control: int, version: Version) -> ControlInfo:
    func = control & 0x1F
    names = FUNC_2007 if version is Version.V2007 else FUNC_1997
    return ControlInfo(
        from_slave=bool(control & 0x80),
        abnormal=bool(control & 0x40),
        has_follow=bool(control & 0x20),
        func=func,
        func_name=names.get(func, f"功能码 {func:02X}H"),
    )


def describe_control(control: int, version: Version) -> str:
    info = explain_control(control, version)
    tag = "1997 · " if version is Version.V1997 else ""
    if not info.from_slave:
        return f"主站请求 · {tag}{info.func_name}"
    if info.abnormal:
        state = "异常"
    else:
        state = "正常 · 有后续帧" if info.has_follow else "正常 · 无后续帧"
    return f"从站应答 · {state} · {tag}{info.func_name}"


def explain_err(err: int) -> list[tuple[int, str]]:
    return [(bit, text) for bit, text in ERR_BITS.items() if err & (1 << bit)]
