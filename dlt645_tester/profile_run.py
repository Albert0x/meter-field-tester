"""按表型模板读取全部 ECOWatch 点、读 CT/PT 变比，并给出建议倍率与校验提示（扩展计划 阶段 3/4）。"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable

from .checks import CheckRow, RowStatus
from .protocol.modbus.frame import register_ref
from .protocol.profile import ECOWATCH_TAGS, SIDES, Evaluation, PointDef, Profile, evaluate
from .session import Outcome, ReadResult, Session, StopRequested
from .session_modbus import ModbusSession

__all__ = ["TagResult", "ProfileReport", "run_profile", "GROUP_TAGS", "GROUP_RATIO", "GROUP_FINDINGS"]

GROUP_TAGS = "ECOWatch 点位"
GROUP_RATIO = "变比"
GROUP_FINDINGS = "校验"


@dataclass(frozen=True)
class TagResult:
    point: PointDef
    text: str
    value: float | None
    outcome: Outcome
    hint: str


@dataclass
class ProfileReport:
    profile: Profile
    target: str                      # 645 表号 或 Modbus 站号
    comm: str                        # 端口 波特率 格式
    ct: float | None = None
    pt: float | None = None
    ct_text: str = "未定义"
    pt_text: str = "未定义"
    results: list[TagResult] = field(default_factory=list)
    evaluation: Evaluation | None = None


_STATUS = {Outcome.OK: RowStatus.PASS, Outcome.ABNORMAL: RowStatus.UNSUPPORTED,
           Outcome.ADDRESS_MISMATCH: RowStatus.WARN}


def _number(r: ReadResult) -> float | None:
    if r.outcome is not Outcome.OK or r.decoded is None or not r.decoded.ok:
        return None
    v = r.decoded.value
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v.isdigit():      # 645 的 NNNNNN（变比）解码为数字串
        return float(int(v))
    return None


def _scale_text(scale: float | None) -> str:
    return "待核对" if scale is None else f"{scale:g}"


def run_profile(profile: Profile, *, target: str, comm: str, on_row: Callable[[CheckRow], None],
                stop_event: threading.Event, session: Session | None = None,
                mb: ModbusSession | None = None) -> ProfileReport:
    """target：645 为 12 位表号；Modbus 为站号文本。"""
    is_645 = profile.protocol == "645"
    if is_645 and session is None or not is_645 and mb is None:
        raise ValueError("缺少与模板协议对应的会话")
    report = ProfileReport(profile, target, comm)
    slave = 0 if is_645 else int(target)

    def read(item=None, point=None) -> ReadResult:
        if is_645:
            return session.read_item(target, item)
        return mb.read_point(slave, point)

    def where(item=None, point=None) -> str:
        if item is not None:
            return f"DI {item.di:08X}"
        return f"{point.func:02X}H 地址 {point.address}（{register_ref(point.func, point.address)}）"

    log = session or mb
    log.info(f"按模板读取「{profile.name}」{'（未经真表核对）' if not profile.verified else ''}")

    # 1. 变比
    for key, label, rdef in (("ct", "CT 电流互感器变比", profile.ct), ("pt", "PT 电压互感器变比", profile.pt)):
        if stop_event.is_set():
            raise StopRequested()
        if rdef is None:
            on_row(CheckRow(f"ratio:{key}", GROUP_RATIO, label, "—", RowStatus.SKIPPED, "模板未定义读取位置，请按铭牌确认"))
            continue
        r = read(rdef.item, rdef.point)
        value = _number(r)
        text = f"{value:g}" if value is not None else "—"
        setattr(report, key, value)
        setattr(report, f"{key}_text", text if value is not None else r.hint)
        if value is not None:
            status = RowStatus.PASS
        elif r.outcome is Outcome.ABNORMAL:
            status = RowStatus.UNSUPPORTED      # 表不支持读变比（直通表或老表常见）
        else:
            status = RowStatus.FAIL
        detail = where(rdef.item, rdef.point) + ("" if value is not None else f"；{r.hint}；请按铭牌确认")
        on_row(CheckRow(f"ratio:{key}", GROUP_RATIO, label, text, status, detail))

    # 2. 各点
    for p in profile.points:
        if stop_event.is_set():
            raise StopRequested()
        r = read(p.item, p.point)
        value = _number(r)
        text = r.decoded.text if (r.outcome is Outcome.OK and r.decoded) else "—"
        report.results.append(TagResult(p, text, value, r.outcome, r.hint))
        detail = where(p.item, p.point) if r.outcome is Outcome.OK else r.hint
        on_row(CheckRow(f"tag:{p.tag}", GROUP_TAGS, f"{p.tag} {p.name}", text,
                        _STATUS.get(r.outcome, RowStatus.FAIL), detail))
    defined = {p.tag for p in profile.points}
    for tag, name in ECOWATCH_TAGS.items():
        if tag not in defined:
            on_row(CheckRow(f"tag:{tag}", GROUP_TAGS, f"{tag} {name}", "—", RowStatus.SKIPPED, "模板未定义此点"))

    # 3. 评估：建议倍率 + 合理性校验
    values = {t.point.tag: t.value for t in report.results}
    ev = evaluate(profile, values, report.ct, report.pt)
    report.evaluation = ev
    for t in report.results:
        if t.outcome is not Outcome.OK:
            continue
        scale = ev.scales.get(t.point.tag)
        detail = f"{where(t.point.item, t.point.point)}；{SIDES[t.point.side]}；建议倍率 {_scale_text(scale)}"
        on_row(CheckRow(f"tag:{t.point.tag}", GROUP_TAGS, f"{t.point.tag} {t.point.name}", t.text,
                        RowStatus.PASS, detail))
    for i, f in enumerate(ev.findings):
        status = RowStatus.NOTICE if f.level == "warn" else RowStatus.TIP
        on_row(CheckRow(f"find:{i}", GROUP_FINDINGS, "注意" if f.level == "warn" else "提示", "", status, f.text))
        log.info(("⚠ " if f.level == "warn" else "") + f.text)
    return report
