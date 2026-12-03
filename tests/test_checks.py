import threading
from dlt645_tester.checks import *
from dlt645_tester.session import Session, Settings
from dlt645_tester.transport.sim_transport import SimTransport, SimScenario

A = "000012345678"


def mk(**kw):
    t = SimTransport(**kw)
    t.open()
    return Session(t, lambda e: None, Settings(timeout_s=0.05, inter_byte_s=0.02, retries=1))


def check(s, address=A, stop=None):
    rows = {}
    summ = run_check(s, address, lambda r: rows.__setitem__(r.key, r), stop or threading.Event())
    return summ, rows


def test_three_phase():
    summ, rows = check(mk())
    assert summ.verdict is Verdict.OK_2007
    assert summ.message == "通信正常，电表支持 DL/T 645-2007（成功 18 项 / 不支持 0 项 / 失败 0 项）"
    assert rows["02010100"].value == "220.1 V" and rows["address"].status is RowStatus.INFO


def test_single_phase():
    summ, rows = check(mk(scenario=SimScenario.SINGLE_PHASE_2007))
    assert (summ.passed, summ.unsupported, summ.failed) == (12, 6, 0)
    assert rows["02010200"].status is RowStatus.UNSUPPORTED


def test_auto_address():
    summ, rows = check(mk(), address=None)
    assert summ.address == A and rows["address"].status is RowStatus.PASS


def test_meter_1997():
    s = mk(scenario=SimScenario.METER_1997)
    summ, rows = check(s)
    assert summ.verdict is Verdict.ONLY_1997
    assert summ.message == "该表应答 DL/T 645-1997，不支持 DL/T 645-2007；485 通信线正常（1997 应答波特率 1200）"
    assert s.transport.baudrate == 2400
    assert sum(r.status is RowStatus.SKIPPED for r in rows.values()) == 15
    assert rows["probe1997"].status is RowStatus.PROBE_YES and rows["probe1997"].value == "12345.67 kWh"


def test_silent():
    summ, rows = check(mk(scenario=SimScenario.SILENT))
    assert summ.verdict is Verdict.NO_RESPONSE and summ.message.startswith("电表无应答：")
    assert rows["probe1997"].status is RowStatus.PROBE_NO


def test_garbled():
    summ, _ = check(mk(garble=True))
    assert summ.verdict is Verdict.BAD_COMM and summ.message.startswith("收到数据但无法正确通信：")


def test_address_failed_1997():
    summ, _ = check(mk(scenario=SimScenario.METER_1997), address=None)
    assert summ.verdict is Verdict.ADDRESS_FAILED
    assert "；1997 试探：该表应答 DL/T 645-1997（波特率 1200）" in summ.message


def test_stop():
    stop = threading.Event()
    rows = {}

    def on_row(r):
        rows[r.key] = r
        if r.key == "02010100":
            stop.set()

    summ = run_check(mk(), A, on_row, stop)
    assert summ.verdict is Verdict.STOPPED and rows["00020000"].status is RowStatus.SKIPPED


def test_scan_baud():
    s = mk(meter_baud=4800)
    assert scan_baud(s, A) == 4800 and s.transport.baudrate == 4800
    s = mk(scenario=SimScenario.SILENT)
    assert scan_baud(s, None) is None and s.transport.baudrate == 2400


def test_initial_rows():
    rows = initial_rows()
    assert len(rows) == 20 and rows[0].key == "address" and rows[-1].key == "probe1997"


def test_stop_during_probe_returns_stopped_and_restores_baud():
    import time
    stop = threading.Event()
    t = SimTransport(scenario=SimScenario.SILENT)
    t.open()
    s = Session(t, lambda e: None, Settings(timeout_s=0.2, inter_byte_s=0.05, retries=0), stop)
    threading.Timer(0.7, stop.set).start()
    t0 = time.monotonic()
    summ = run_check(s, A, lambda r: None, stop)
    assert summ.verdict is Verdict.STOPPED
    assert time.monotonic() - t0 < 1.0 and t.baudrate == 2400


def test_stop_during_scan_restores_baud():
    import pytest
    from dlt645_tester.session import StopRequested
    stop = threading.Event()
    t = SimTransport(scenario=SimScenario.SILENT)
    t.open()
    s = Session(t, lambda e: None, Settings(timeout_s=0.2, inter_byte_s=0.05, retries=0), stop)
    threading.Timer(0.1, stop.set).start()
    with pytest.raises(StopRequested):
        scan_baud(s, A)
    assert t.baudrate == 2400
