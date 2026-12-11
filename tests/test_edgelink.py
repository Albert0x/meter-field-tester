"""EdgeLink 点表导出：列内容对照圣晖现场导出文件（导出.xls / 导入_红外读表头_Modbus.xls）。"""
import struct

from dlt645_tester.edgelink import TAG_HEADER, edgelink_rows, write_edgelink_xls
from dlt645_tester.profile_run import ProfileReport, TagResult
from dlt645_tester.protocol.profile import evaluate
from dlt645_tester.session import Outcome
from dlt645_tester.xls_writer import Workbook

from test_profile import builtin


def report_for(key, values, ct=None, pt=None, keep=None):
    prof = builtin()[key]
    res = [TagResult(p, "x", values.get(p.tag, 1.0), Outcome.OK, "") for p in prof.points
           if keep is None or p.tag in keep]
    rep = ProfileReport(prof, "1", "SIM", ct, pt, results=res)
    rep.evaluation = evaluate(prof, {r.point.tag: r.value for r in res}, ct, pt)
    return rep


def by_name(rows):
    return {r[0]: dict(zip(TAG_HEADER, r)) for r in rows}


def test_645_rows_match_field_export():
    rows, warns = edgelink_rows(report_for("dlt645_generic_3p", {}, 120, 1, {"E", "P", "Ua", "Ia", "PF", "F"}), "林洋A")
    r = by_name(rows)
    assert set(r) == {"林洋A:E", "林洋A:P", "林洋A:UL1", "林洋A:IL1", "林洋A:PFT", "林洋A:F"}
    e = r["林洋A:E"]
    assert (e["address"], e["length"], e["conversionType"], e["template"]) == ("00.01.00.00", "32", "130", 0.0)
    assert r["林洋A:P"]["length"] == "24" and r["林洋A:F"]["address"] == "02.80.00.02"
    # 通用 645 模板 side=unknown → 不乘 CT，并提醒
    assert e["Scale.scale"] == 0.01 and r["林洋A:P"]["Scale.scale"] == 0.0001
    assert any(w.startswith("E：") for w in warns) and not any(w.startswith("PF：") for w in warns)


def test_modbus_rows_match_field_export():
    rows, warns = edgelink_rows(report_for("usr_ir_485rtu", {}), "红外B")
    r = by_name(rows)
    assert r["红外B:E"]["address"] == "402001" and r["红外B:E"]["conversionType"] == "21"
    assert r["红外B:P"]["address"] == "402029" and r["红外B:P"]["conversionType"] == "22"
    assert r["红外B:IL1"]["address"] == "402052" and r["红外B:IL1"]["length"] == "32"
    assert r["红外B:UL1"]["length"] == "16" and r["红外B:PFT"]["Scale.scale"] == 0.001
    assert r["红外B:P"]["Scale.spanLow"] == -2147483648.0 and r["红外B:P"]["template"] == 1.0


def test_secondary_points_get_ct_pt_multiplied():
    rows, warns = edgelink_rows(report_for("demo_modbus_sim", {}, 80, 1), "演示")
    r = by_name(rows)
    assert r["演示:IL1"]["Scale.scale"] == 80.0 and r["演示:IL1"]["conversionType"] == "25"
    assert r["演示:E"]["Scale.scale"] == 1.0      # E 在演示模板里是一次值
    assert not [w for w in warns if "倍率" in w]


def test_xls_is_ole2_with_all_sheets(tmp_path):
    out = tmp_path / "t.xls"
    write_edgelink_xls(report_for("usr_ir_485rtu", {}), "红外B", out)
    data = out.read_bytes()
    assert data[:8] == bytes.fromhex("D0CF11E0A1B11AE1") and len(data) % 512 == 0
    for s in ("红外B:E", "402001", "User Tag", "Stats Tag"):
        assert s.encode("utf-16-le") in data


def test_workbook_rejects_bad_sheet_name():
    import pytest
    wb = Workbook()
    with pytest.raises(ValueError):
        wb.add_sheet("a:b")


def test_assume_secondary_matches_linyang_field_scales():
    rep = report_for("dlt645_generic_3p", {}, 120, 1, {"E", "P", "Ua", "Ia", "PF"})
    from dlt645_tester.edgelink import has_unconfirmed
    assert has_unconfirmed(rep)
    rows, warns = edgelink_rows(rep, "林洋A", assume_secondary=True)
    r = by_name(rows)
    # 与圣晖现场导出.xls 中 林洋A 完全一致
    assert (r["林洋A:E"]["Scale.scale"], r["林洋A:P"]["Scale.scale"], r["林洋A:IL1"]["Scale.scale"],
            r["林洋A:UL1"]["Scale.scale"], r["林洋A:PFT"]["Scale.scale"]) == (1.2, 0.012, 0.12, 0.1, 0.001)
    assert warns == []


def test_ct1_pt1_needs_no_question():
    rep = report_for("dlt645_generic_3p", {}, 1, 1, {"E"})
    from dlt645_tester.edgelink import has_unconfirmed
    assert not has_unconfirmed(rep) and edgelink_rows(rep, "x")[1] == []
