import json
import threading

import pytest

from dlt645_tester.checks import RowStatus
from dlt645_tester.profile_run import run_profile
from dlt645_tester.protocol.profile import (
    ProfileError, evaluate, load_profiles, multiplier, parse_profile, quantity_of,
)
from dlt645_tester.session import Session, Settings
from dlt645_tester.session_modbus import ModbusSession
from dlt645_tester.transport.sim_modbus import SIM_HOLDING, SimModbusTransport
from dlt645_tester.transport.sim_transport import SimTransport
from pathlib import Path

BUILTIN = Path(__file__).resolve().parent.parent / "dlt645_tester" / "profiles"


def builtin():
    profiles, errors = load_profiles(BUILTIN)
    assert errors == []
    return {p.key: p for p in profiles}


def test_builtin_profiles_load():
    ps = builtin()
    assert ps["dlt645_generic_3p"].protocol == "645" and len(ps["dlt645_generic_3p"].points) == 24
    assert ps["demo_modbus_sim"].ct.point.address == 257


def test_quantity_and_multiplier():
    assert [quantity_of(t) for t in ("Ua", "Uab", "Ia", "P", "Qa", "S", "E", "PF", "PFa", "F")] == \
        ["U", "U", "I", "W", "W", "W", "W", "N", "N", "N"]
    assert multiplier("Ia", 80, 100) == 80 and multiplier("Ua", 80, 100) == 100
    assert multiplier("E", 80, 100) == 8000 and multiplier("PF", 80, 100) == 1


BASE = {"protocol": "modbus", "points": [{"tag": "Ua", "func": 3, "address": 0}]}


@pytest.mark.parametrize("patch,msg", [
    ({"protocol": "x"}, "protocol"),
    ({"points": []}, "没有任何点"),
    ({"points": [{"tag": "Uxx", "func": 3, "address": 0}]}, "标准点位"),
    ({"points": [{"tag": "Ua", "func": 6, "address": 0}]}, "03H/04H"),
    ({"points": [{"tag": "Ua", "func": 3}]}, "缺少字段"),
    ({"points": [{"tag": "Ua", "func": 3, "address": 0, "side": "x"}]}, "side"),
    ({"points": [{"tag": "Ua", "func": 3, "address": 0}, {"tag": "Ua", "func": 3, "address": 2}]}, "重复"),
    ({"protocol": "645", "points": [{"tag": "Ua", "di": "12345678"}]}, "未收录"),
])
def test_profile_validation(patch, msg):
    with pytest.raises(ProfileError, match=msg):
        parse_profile({**BASE, **patch}, "t")


def test_user_dir_overrides_and_reports_bad_files(tmp_path):
    (tmp_path / "demo_modbus_sim.json").write_text(json.dumps({**BASE, "name": "覆盖"}), encoding="utf-8")
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    profiles, errors = load_profiles(BUILTIN, tmp_path)
    assert {p.key: p.name for p in profiles}["demo_modbus_sim"] == "覆盖"
    assert len(errors) == 1 and "bad" in errors[0]


@pytest.mark.parametrize("patch", [
    {"points": None}, {"points": [None]}, {"baud": "abc"}, {"ratio": []}, {"ratio": {"ct": "invalid"}},
])
def test_malformed_profile_does_not_prevent_loading_other_profiles(tmp_path, patch):
    (tmp_path / "demo_modbus_sim.json").write_text(json.dumps({**BASE, **patch}), encoding="utf-8")
    profiles, errors = load_profiles(BUILTIN, tmp_path)
    assert any(p.key == "demo_modbus_sim" and len(p.points) > 1 for p in profiles)
    assert len(errors) == 1 and "demo_modbus_sim" in errors[0]


def _prof(side, tags=("Ua", "Ia", "P", "PF", "E")):
    pts = [{"tag": t, "func": 3, "address": 2 * i, "side": side} for i, t in enumerate(tags)]
    return parse_profile({"protocol": "modbus", "points": pts}, "t")


def test_evaluate_scales_by_side():
    ev = evaluate(_prof("secondary"), {}, 80, 100)
    assert ev.scales == {"Ua": 100, "Ia": 80, "P": 8000, "PF": 1, "E": 8000}
    assert set(evaluate(_prof("primary"), {}, 80, 100).scales.values()) == {1}
    ev = evaluate(_prof("unknown"), {}, 80, 100)
    assert ev.scales["Ia"] is None and ev.scales["PF"] == 1
    assert any("液晶屏" in f.text for f in ev.findings)


def test_evaluate_missing_ratio():
    ev = evaluate(_prof("secondary"), {}, None, 1)
    assert ev.scales["Ia"] is None and ev.scales["Ua"] == 1
    assert any("变比" in f.text for f in ev.findings if f.level == "warn")


def test_check_secondary_current_too_big():
    ev = evaluate(_prof("secondary"), {"Ia": 120.0}, 80, 1)
    assert any("更像一次值" in f.text for f in ev.findings)
    ev = evaluate(_prof("secondary"), {"Ia": 3.2}, 80, 1)
    assert not any("更像一次值" in f.text for f in ev.findings)


def test_check_power_consistency():
    pts = [{"tag": t, "func": 3, "address": 2 * i, "side": "secondary"}
           for i, t in enumerate(("Ua", "Ub", "Uc", "Ia", "Ib", "Ic", "PF", "P"))]
    prof = parse_profile({"protocol": "modbus", "points": pts}, "t")
    vals = {"Ua": 220, "Ub": 220, "Uc": 220, "Ia": 4, "Ib": 4, "Ic": 4, "PF": 1.0}
    assert any("数量级一致" in f.text for f in evaluate(prof, {**vals, "P": 2.64}, 80, 1).findings)
    assert any("相差" in f.text for f in evaluate(prof, {**vals, "P": 211.2}, 80, 1).findings)


def _run(profile, session=None, mb=None, target="1"):
    rows = []
    rep = run_profile(profile, target=target, comm="SIM", on_row=rows.append, stop_event=threading.Event(),
                      session=session, mb=mb)
    return rep, {r.key: r for r in rows}


def test_run_demo_modbus_profile():
    t = SimModbusTransport()
    t.open()
    rep, rows = _run(builtin()["demo_modbus_sim"], mb=ModbusSession(t, lambda e: None, Settings(0.2, 0.05, 0)))
    assert rep.ct == 80 and rep.pt == 1
    assert rows["tag:Ua"].value == "220.1 V" and "建议倍率 1" in rows["tag:Ua"].detail
    assert "建议倍率 80" in rows["tag:Ia"].detail and "建议倍率 1" in rows["tag:E"].detail
    assert rows["tag:Uab"].status is RowStatus.SKIPPED
    assert not any(r.status is RowStatus.NOTICE for r in rows.values())   # 演示数据应通过校验


def test_invalid_modbus_value_fails_profile_point(monkeypatch):
    monkeypatch.setitem(SIM_HOLDING, 0, 0x7FC0)
    monkeypatch.setitem(SIM_HOLDING, 1, 0)
    t = SimModbusTransport()
    t.open()
    rep, rows = _run(builtin()["demo_modbus_sim"], mb=ModbusSession(t, lambda e: None, Settings(0.2, 0.05, 0)))
    first = rep.results[0]
    assert first.point.tag == "Ua" and first.outcome.name != "OK"
    assert first.value is None and rows["tag:Ua"].status is RowStatus.FAIL
    assert "非法浮点数" in rows["tag:Ua"].detail


def test_run_645_generic_profile_flags_unknown_side():
    t = SimTransport()
    t.open()
    rep, rows = _run(builtin()["dlt645_generic_3p"], session=Session(t, lambda e: None, Settings(0.2, 0.05, 0)),
                     target="000012345678")
    assert rep.ct == 80 and rep.pt == 1
    assert rows["tag:Qa"].value == "0.0411 kvar" and "待核对" in rows["tag:Qa"].detail
    notices = [r.detail for r in rows.values() if r.status is RowStatus.NOTICE]
    assert any("液晶屏" in n for n in notices)
    assert not any("更像一次值" in n for n in notices)   # 模拟表电流 1.234A，在二次额定以内
    tips = [r.detail for r in rows.values() if r.status is RowStatus.TIP]
    assert any("数量级一致" in t for t in tips)


def test_usr_ir_profile():
    p = builtin()["usr_ir_485rtu"]
    assert p.verified and p.baud == 9600 and {x.tag for x in p.points} >= {"E", "P", "Ia"}
    assert next(x for x in p.points if x.tag == "Ia").point.count == 2


def test_brand_profiles_unverified_and_sourced():
    ps = builtin()
    for key in ("chint_dtsu666", "acrel_dtsd1352", "acrel_adl400", "eastron_sdm630", "eastron_sdm120",
                "schneider_iem3255", "gavazzi_em24"):
        p = ps[key]
        assert p.protocol == "modbus" and not p.verified and "http" in p.note
        assert {"E", "P"} <= {x.tag for x in p.points}
