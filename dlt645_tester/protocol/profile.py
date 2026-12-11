"""表型模板：ECOWatch 点名 → 645 数据标识或 Modbus 寄存器，以及 CT/PT 变比与一次/二次侧判定。

模板是 JSON 文件（见 profiles/README.md）。内置模板随程序发布；程序目录下 profiles/ 里的
同名文件会覆盖内置的，现场可直接放入新模板，不必重新打包。

一次/二次侧（side）：
- primary：表内已乘好变比，读数就是一次值 → 建议倍率 = 1
- secondary：读数是二次值 → 建议倍率 = 电压 PT、电流 CT、功率/电能 CT×PT
- unknown：模板作者也不确定 → 不给倍率，提示对照电表液晶屏核对
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .catalog import DataItem, find_item
from .modbus.decode import ModbusPoint

__all__ = [
    "ECOWATCH_TAGS", "SIDES", "PointDef", "RatioDef", "Profile", "ProfileError", "load_profile",
    "load_profiles", "parse_profile", "quantity_of", "multiplier", "TagValue", "Finding", "Evaluation",
    "evaluate",
]

# ECOWatch 标准点位（iEMS.ECOWatch 标准 Tag 点位规范 V1.1）。E/P 为能源管理必需，其余供电力管理
ECOWATCH_TAGS: dict[str, str] = {
    "E": "总有功电能", "P": "总有功功率",
    "Ua": "A相电压", "Ub": "B相电压", "Uc": "C相电压",
    "Uab": "AB线电压", "Ubc": "BC线电压", "Uca": "CA线电压",
    "Ia": "A相电流", "Ib": "B相电流", "Ic": "C相电流",
    "Pa": "A相有功功率", "Pb": "B相有功功率", "Pc": "C相有功功率",
    "Q": "总无功功率", "Qa": "A相无功功率", "Qb": "B相无功功率", "Qc": "C相无功功率",
    "S": "总视在功率", "Sa": "A相视在功率", "Sb": "B相视在功率", "Sc": "C相视在功率",
    "PF": "总功率因数", "PFa": "A相功率因数", "PFb": "B相功率因数", "PFc": "C相功率因数",
    "F": "频率",
}
SIDES = {"primary": "一次值", "secondary": "二次值", "unknown": "待核对"}
SECONDARY_RATED_A = 6.0   # 二次额定 5A（留 20% 余量）；超过它的"二次电流"更像一次值


class ProfileError(ValueError):
    """模板文件格式错误。"""


def quantity_of(tag: str) -> str:
    """点名 → 物理量类别：U 电压、I 电流、W 功率/电能、N 无需变比（功率因数、频率）。"""
    if tag.startswith("PF") or tag == "F":
        return "N"
    head = tag[0]
    if head == "U":
        return "U"
    if head == "I":
        return "I"
    if head in "PQSE":
        return "W"
    return "N"


def multiplier(tag: str, ct: float, pt: float) -> float:
    q = quantity_of(tag)
    return {"U": pt, "I": ct, "W": ct * pt}.get(q, 1.0)


@dataclass(frozen=True)
class PointDef:
    tag: str
    name: str
    side: str
    item: DataItem | None = None          # 645
    point: ModbusPoint | None = None      # Modbus

    @property
    def address_text(self) -> str:
        if self.item is not None:
            return f"{self.item.di:08X}"
        return f"{self.point.func:02X}H {self.point.address}"


@dataclass(frozen=True)
class RatioDef:
    item: DataItem | None = None
    point: ModbusPoint | None = None


@dataclass(frozen=True)
class Profile:
    key: str                  # 文件名（不含扩展名）
    name: str
    protocol: str             # "645" | "modbus"
    baud: int
    format: str
    verified: bool
    note: str
    points: tuple[PointDef, ...]
    ct: RatioDef | None = None
    pt: RatioDef | None = None
    source: str = ""          # 来自哪个文件


def _item_of(di_text: str, where: str) -> DataItem:
    try:
        di = int(str(di_text).replace(" ", ""), 16)
    except ValueError:
        raise ProfileError(f"{where}：数据标识「{di_text}」不是十六进制") from None
    item = find_item(di)
    if item is None:
        raise ProfileError(f"{where}：数据标识 {di:08X} 未收录在目录中，无法解码")
    return item


def _mb_point(d: dict, name: str, unit: str, where: str) -> ModbusPoint:
    try:
        return ModbusPoint(name, int(d["func"]), int(d["address"]), str(d.get("dtype", "u16")),
                           str(d.get("order", "ABCD")), float(d.get("scale", 1)), unit)
    except KeyError as exc:
        raise ProfileError(f"{where}：缺少字段 {exc}") from None
    except (TypeError, ValueError, OverflowError) as exc:
        raise ProfileError(f"{where}：{exc}") from None


def _ratio(d: dict | None, protocol: str, where: str) -> RatioDef | None:
    if d is not None and not isinstance(d, dict):
        raise ProfileError(f"{where}：应为对象")
    if not d:
        return None
    if protocol == "645":
        return RatioDef(item=_item_of(d.get("di", ""), where))
    return RatioDef(point=_mb_point(d, where, "", where))


def parse_profile(data: dict, key: str, source: str = "") -> Profile:
    where = f"模板 {key}"
    protocol = str(data.get("protocol", ""))
    if protocol not in ("645", "modbus"):
        raise ProfileError(f"{where}：protocol 应为 645 或 modbus")
    points: list[PointDef] = []
    seen: set[str] = set()
    raw_points = data.get("points", [])
    if not isinstance(raw_points, list):
        raise ProfileError(f"{where}：points 应为数组")
    for i, p in enumerate(raw_points):
        if not isinstance(p, dict):
            raise ProfileError(f"{where} 第 {i + 1} 个点：应为对象")
        tag = str(p.get("tag", ""))
        pw = f"{where} 第 {i + 1} 个点（{tag or '无点名'}）"
        if tag not in ECOWATCH_TAGS:
            raise ProfileError(f"{pw}：点名应为 ECOWatch 标准点位之一")
        if tag in seen:
            raise ProfileError(f"{pw}：点名重复")
        seen.add(tag)
        side = str(p.get("side", "unknown"))
        if side not in SIDES:
            raise ProfileError(f"{pw}：side 应为 primary / secondary / unknown")
        name = str(p.get("name") or ECOWATCH_TAGS[tag])
        if protocol == "645":
            points.append(PointDef(tag, name, side, item=_item_of(p.get("di", ""), pw)))
        else:
            points.append(PointDef(tag, name, side, point=_mb_point(p, name, str(p.get("unit", "")), pw)))
    if not points:
        raise ProfileError(f"{where}：没有任何点")
    ratio = data.get("ratio")
    if ratio is None:
        ratio = {}
    if not isinstance(ratio, dict):
        raise ProfileError(f"{where}：ratio 应为对象")
    try:
        baud = int(data.get("baud", 2400 if protocol == "645" else 9600))
    except (TypeError, ValueError, OverflowError):
        raise ProfileError(f"{where}：baud 应为正整数") from None
    if baud <= 0:
        raise ProfileError(f"{where}：baud 应为正整数")
    return Profile(
        key=key, name=str(data.get("name") or key), protocol=protocol,
        baud=baud,
        format=str(data.get("format", "8E1" if protocol == "645" else "8N1")),
        verified=bool(data.get("verified", False)), note=str(data.get("note", "")),
        points=tuple(points), ct=_ratio(ratio.get("ct"), protocol, f"{where} CT 变比"),
        pt=_ratio(ratio.get("pt"), protocol, f"{where} PT 变比"), source=source,
    )


def load_profile(path: Path) -> Profile:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProfileError(f"模板 {Path(path).name} 不是合法 JSON：{exc}") from None
    except UnicodeDecodeError:
        raise ProfileError(f"模板 {Path(path).name} 应使用 UTF-8 编码") from None
    if not isinstance(data, dict):
        raise ProfileError(f"模板 {Path(path).name} 顶层应为对象")
    return parse_profile(data, Path(path).stem, str(path))


def load_profiles(*dirs: Path) -> tuple[list[Profile], list[str]]:
    """按顺序加载各目录的 *.json，后面目录的同名模板覆盖前面的。返回 (模板列表, 错误信息列表)。"""
    found: dict[str, Profile] = {}
    errors: list[str] = []
    for d in dirs:
        if not d or not Path(d).is_dir():
            continue
        for path in sorted(Path(d).glob("*.json")):
            try:
                found[path.stem] = load_profile(path)
            except (ProfileError, OSError) as exc:
                errors.append(str(exc))
    return sorted(found.values(), key=lambda p: (p.protocol, p.name)), errors


# --- 读数评估 ---
@dataclass(frozen=True)
class TagValue:
    """一个点的读取结果（会话层读完后交给 evaluate）。"""
    tag: str
    value: float | None       # 解码后的数值；读失败为 None


@dataclass(frozen=True)
class Finding:
    level: str                # "warn" | "info"
    text: str


@dataclass
class Evaluation:
    scales: dict[str, float | None] = field(default_factory=dict)   # 点名 → 建议倍率（None=待核对）
    findings: list[Finding] = field(default_factory=list)


def evaluate(profile: Profile, values: dict[str, float | None], ct: float | None, pt: float | None) -> Evaluation:
    """根据模板的 side、读到的变比和读数，给出各点建议倍率与合理性提示。"""
    ev = Evaluation()
    ct_v = ct if ct and ct > 0 else None
    pt_v = pt if pt and pt > 0 else None
    for p in profile.points:
        q = quantity_of(p.tag)
        if q == "N" or p.side == "primary":
            ev.scales[p.tag] = 1.0
        elif p.side == "secondary":
            need_ct = q in ("I", "W")
            need_pt = q in ("U", "W")
            if (need_ct and ct_v is None) or (need_pt and pt_v is None):
                ev.scales[p.tag] = None
            else:
                ev.scales[p.tag] = multiplier(p.tag, ct_v or 1.0, pt_v or 1.0)
        else:
            ev.scales[p.tag] = None

    if any(s is None for s in ev.scales.values()):
        if any(p.side == "secondary" for p in profile.points) and (ct_v is None or pt_v is None):
            ev.findings.append(Finding("warn", "未读到 CT/PT 变比：二次值点无法计算倍率，请按铭牌手工输入变比"))
        if any(p.side == "unknown" for p in profile.points):
            ev.findings.append(Finding("warn", "模板未确认读数是一次值还是二次值：请对照电表液晶屏读数核对后再定倍率"))

    # 校验 1：接互感器（CT>1）时，二次电流不可能远超 5A
    if ct_v and ct_v > 1:
        for p in profile.points:
            if quantity_of(p.tag) != "I" or p.side == "primary":
                continue
            v = values.get(p.tag)
            if v is not None and abs(v) > SECONDARY_RATED_A:
                ev.findings.append(Finding(
                    "warn", f"{p.tag}={v:g}A，CT={ct_v:g}：二次电流不应超过约 5A，该读数更像一次值"
                            f"（模板标为{SIDES[p.side]}，可能标错）"))

    # 校验 2：U×I×PF 估算的总有功功率与读到的 P 数量级是否一致（同一侧读数之间比较）
    p_read = values.get("P")
    est = 0.0
    phases = 0
    for ph in "abc":
        u, i, pf = values.get(f"U{ph}"), values.get(f"I{ph}"), values.get(f"PF{ph}", values.get("PF"))
        if u is not None and i is not None and pf is not None:
            est += u * i * abs(pf) / 1000
            phases += 1
    if phases and p_read is not None and abs(p_read) > 0.01 and est > 0.01:
        ratio = abs(p_read) / est
        if ratio > 10 or ratio < 0.1:
            ev.findings.append(Finding(
                "warn", f"P={p_read:g}kW 与 U×I×PF 估算的 {est:.3g}kW 相差 {ratio:.3g} 倍："
                        "功率与电压/电流可能不在同一侧（一次/二次），或模板倍率/单位有误"))
        else:
            ev.findings.append(Finding(
                "info", f"P={p_read:g}kW 与 U×I×PF 估算 {est:.3g}kW 数量级一致"))
    ev.findings.append(Finding("info", "以上校验只能发现明显错误；最终以电表液晶屏读数核对为准"))
    return ev
