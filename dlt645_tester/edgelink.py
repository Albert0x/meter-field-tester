"""把按模板读取的结果导出为 EdgeLink Studio 可导入的点表（.xls）。

格式依据：圣晖/超颖现场 EdgeLink 导出文件（9 份）逐列比对得出——
- 每个设备一个工作表，表名 = 设备名；点名 = "设备名:点名"；另带空的 User Tag / Calc Tag / Stats Tag 表。
- 645：address 写成 "00.01.00.00" 式 DI，length = 字节数×8，conversionType 130，template 0。
- Modbus：address 写 6 位习惯编号（03H→4xxxxx、04H→3xxxxx，= 0 基地址 + 1），template 1；
  conversionType 21=无符号 22=有符号 25=32 位浮点，length 16/32。
- Scale.scale = 解码倍率 × CT/PT 建议倍率（圣晖林洋A：E 0.01×120 = 1.2）。
点名按 ECOWatch 电表 16 点规范：Ua→UL1、Uab→UL12、Ia→IL1、PF→PFT、PFa→PFL1，E/P/F 不变。
"""
from __future__ import annotations

from pathlib import Path

from .profile_run import ProfileReport
from .protocol.profile import multiplier
from .xls_writer import Workbook

__all__ = ["EDGELINK_NAMES", "TAG_HEADER", "edgelink_rows", "has_unconfirmed", "write_edgelink_xls"]

TAG_HEADER = ("name", "type", "initialValue", "dataType", "address", "Scale.spanLow", "Scale.spanHigh",
              "signalReverse", "description", "scalingType", "Scale.scale", "Scale.bias", "Scale.outputLow",
              "Scale.outputHigh", "Scale.clampToLow", "Scale.clampToHigh", "Scale.clampToZero", "readWrite",
              "template", "length", "conversionType", "startBit", "scanRate", "desciptors_0", "desciptors_1",
              "ElectricalAttribute")
_EXTRA_SHEETS = {
    "User Tag": ("name", "type", "initialValue", "dataType", "description", "readWrite", "retain", "spanHigh",
                 "spanLow", "desciptors_0", "desciptors_1", "ElectricalAttribute"),
    "Calc Tag": ("name", "type", "initialValue", "period", "description", "expression", "dataType", "readWrite",
                 "parametersA", "parametersB", "parametersC", "parametersD", "parametersE", "parametersF",
                 "parametersG", "parametersH", "spanHigh", "spanLow", "ElectricalAttribute"),
    "Stats Tag": ("name", "refer_tag", "stats_type", "update_cycle_type", "update_cycle", "description",
                  "ElectricalAttribute"),
}

EDGELINK_NAMES = {
    "Ua": "UL1", "Ub": "UL2", "Uc": "UL3", "Uab": "UL12", "Ubc": "UL23", "Uca": "UL31",
    "Ia": "IL1", "Ib": "IL2", "Ic": "IL3", "PF": "PFT", "PFa": "PFL1", "PFb": "PFL2", "PFc": "PFL3",
    "Pa": "PL1", "Pb": "PL2", "Pc": "PL3", "Qa": "QL1", "Qb": "QL2", "Qc": "QL3",
    "Sa": "SL1", "Sb": "SL2", "Sc": "SL3",
}

# (length, conversionType) → 量程（照抄现场导出文件）
_SPANS = {("16", "21"): (-32768.0, 32768.0), ("16", "22"): (-32768.0, 32768.0),
          ("32", "21"): (0.0, 4294967295.0), ("32", "22"): (-2147483648.0, 2147483648.0),
          ("32", "25"): (0.0, 1000.0)}
_MB_TYPES = {"u16": ("16", "21"), "i16": ("16", "22"), "u32": ("32", "21"), "i32": ("32", "22"),
             "f32": ("32", "25")}


def _decimals_scale(pattern: str) -> float:
    return 10.0 ** -len(pattern.split(".", 1)[1]) if "." in pattern else 1.0


def _clean(x: float) -> float:
    return float(f"{x:.10g}")       # 0.0001×120 → 0.012，不留 0.012000000000000002


def _ratios(report: ProfileReport) -> tuple[float, float] | None:
    ct = report.ct if report.ct and report.ct > 0 else 1.0
    pt = report.pt if report.pt and report.pt > 0 else 1.0
    return (ct, pt) if ct * pt != 1.0 else None


def has_unconfirmed(report: ProfileReport) -> bool:
    """是否存在「一次/二次未确认、且变比不为 1」的点——导出前需要现场人员拍板。"""
    scales = report.evaluation.scales if report.evaluation else {}
    return _ratios(report) is not None and any(
        scales.get(t.point.tag) is None and multiplier(t.point.tag, 2.0, 2.0) != 1.0 for t in report.results)


def edgelink_rows(report: ProfileReport, device: str, *,
                  assume_secondary: bool = False) -> tuple[list[tuple], list[str]]:
    """返回 (点行, 提醒)。提醒是导入前必须人工处理的问题，不能忽略。

    assume_secondary：现场已对照液晶屏确认「未确认」的点读的是二次值，按 CT/PT 乘上去。
    """
    prof = report.profile
    scales = report.evaluation.scales if report.evaluation else {}
    ratios = _ratios(report)
    rows, warns = [], []
    for t in report.results:
        p = t.point
        mult = scales.get(p.tag)
        if mult is None:
            if assume_secondary and ratios:
                mult = multiplier(p.tag, *ratios)
            else:
                mult = 1.0
                if ratios and multiplier(p.tag, 2.0, 2.0) != 1.0:
                    warns.append(f"{p.tag}：一次/二次未确认，倍率按 1 导出，核对液晶屏后在 EdgeLink 里改 Scale.scale")
        if prof.protocol == "645":
            it = p.item
            d = f"{it.di:08X}"
            address = ".".join(d[i:i + 2] for i in range(0, 8, 2))
            length, conv, template = str(it.length * 8), "130", 0.0
            scale = _decimals_scale(it.pattern) * mult
            span = (0.0, 1000.0)
        else:
            mp = p.point
            length, conv = _MB_TYPES[mp.dtype]
            if mp.order != "ABCD" and mp.dtype in ("u32", "i32", "f32"):
                warns.append(f"{p.tag}：字序 {mp.order}，EdgeLink 点表里没有字序列，需在设备/点设置里确认字节序")
            address = f"{4 if mp.func == 3 else 3}{mp.address + 1:05d}"
            template = 1.0
            scale = mp.scale * mult
            span = _SPANS[(length, conv)]
        name = EDGELINK_NAMES.get(p.tag, p.tag)
        rows.append((f"{device}:{name}", 0.0, "0.0", 0.0, address, span[0], span[1], "false", p.name, "2",
                     _clean(scale), 0.0, 0.0, 0.0, "false", "false", "false", "1", template, length, conv,
                     "0", "1", "", "", "customize"))
    return rows, warns


def write_edgelink_xls(report: ProfileReport, device: str, path: Path, *,
                       assume_secondary: bool = False) -> list[str]:
    rows, warns = edgelink_rows(report, device, assume_secondary=assume_secondary)
    wb = Workbook()
    for sheet_name, header, body in [(device, TAG_HEADER, rows)] + [(k, v, []) for k, v in _EXTRA_SHEETS.items()]:
        sh = wb.add_sheet(sheet_name)
        for c, h in enumerate(header):
            sh.write(0, c, h)
        for r, row in enumerate(body, start=1):
            for c, v in enumerate(row):
                sh.write(r, c, v)
    wb.save(path)
    return warns
