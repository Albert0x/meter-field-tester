"""把按模板读取的结果导出为点表 CSV（扩展计划 阶段 5）。

EdgeLink 点表的导入格式尚未拿到样例，这里先输出通用列，Excel 可直接打开（UTF-8 带 BOM）。
地址同时给出 0 基协议地址和习惯编号（40001 式），不擅自换算成某个平台的口径。
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from .profile_run import ProfileReport
from .protocol.modbus.decode import DTYPES
from .protocol.modbus.frame import register_ref
from .protocol.profile import SIDES
from .session import Outcome

__all__ = ["HEADER", "report_rows", "write_csv"]

HEADER = ("点名", "名称", "协议", "表号/站号", "数据标识/功能码", "协议地址(0基)", "习惯编号", "数据类型",
          "字序", "解码倍率", "单位", "一次/二次", "CT", "PT", "建议倍率", "实测值", "状态", "备注")


def _num(v: float | None) -> str:
    return "" if v is None else f"{v:g}"


def report_rows(report: ProfileReport) -> list[tuple[str, ...]]:
    prof = report.profile
    ev = report.evaluation
    rows = []
    for t in report.results:
        p = t.point
        scale = ev.scales.get(p.tag) if ev else None
        if prof.protocol == "645":
            item = p.item
            addr = (f"{item.di:08X}", "", "", f"BCD {item.pattern}", "", "", item.unit)
        else:
            mp = p.point
            addr = (f"{mp.func:02X}H", str(mp.address), register_ref(mp.func, mp.address),
                    f"{mp.dtype}（{DTYPES[mp.dtype][2]}）", mp.order, f"{mp.scale:g}", mp.unit)
        ok = t.outcome is Outcome.OK
        note = "" if ok else t.hint
        if ok and scale is None:
            note = "一次/二次未确认，倍率待核对"
        rows.append((p.tag, p.name, "DL/T 645" if prof.protocol == "645" else "Modbus RTU", report.target,
                     addr[0], addr[1], addr[2], addr[3], addr[4], addr[5], addr[6], SIDES[p.side],
                     _num(report.ct), _num(report.pt), "待核对" if scale is None else f"{scale:g}",
                     t.text if ok else "", t.outcome.value, note))
    return rows


def write_csv(report: ProfileReport, path: Path) -> None:
    findings = report.evaluation.findings if report.evaluation else []
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(("模板", report.profile.name, "导出时间", f"{datetime.now():%Y-%m-%d %H:%M:%S}",
                    "通讯", report.comm, "模板已核对", "是" if report.profile.verified else "否"))
        w.writerow(HEADER)
        w.writerows(report_rows(report))
        if findings:
            w.writerow(())
            for fd in findings:
                w.writerow(("校验", "注意" if fd.level == "warn" else "提示", fd.text))
