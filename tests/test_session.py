import pytest
from dlt645_tester.protocol.catalog import find_item, PROBE_1997
from dlt645_tester.protocol.frame import build_read_2007
from dlt645_tester.session import Session, Settings, Outcome, HINTS
from dlt645_tester.transport.base import TransportError
from dlt645_tester.transport.sim_transport import SimTransport, SimScenario

A = "000012345678"


def mk(**kw):
    t = SimTransport(**kw)
    t.open()
    logs = []
    return Session(t, logs.append, Settings(timeout_s=0.05, inter_byte_s=0.02, retries=1)), logs


def test_read_item_ok():
    s, logs = mk()
    r = s.read_item(A, find_item(0x02010100))
    assert r.outcome is Outcome.OK and r.decoded.text == "220.1 V"
    assert [e.kind for e in logs] == ["tx", "rx"]
    assert logs[0].raw == build_read_2007(A, 0x02010100)
    assert logs[1].summary.endswith("正常应答「A相电压」= 220.1 V") and logs[1].segments


def test_abnormal_single_phase():
    s, logs = mk(scenario=SimScenario.SINGLE_PHASE_2007)
    r = s.read_item(A, find_item(0x02010200))
    assert r.outcome is Outcome.ABNORMAL and r.err == 0x02 and r.hint == HINTS[Outcome.ABNORMAL]
    assert logs[-1].kind == "abnormal"
    assert logs[-1].summary.endswith("异常应答「B相电压」：无请求数据（表不支持此项）")


def test_no_response_retries():
    s, logs = mk(scenario=SimScenario.SILENT)
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.NO_RESPONSE
    assert [e.kind for e in logs] == ["tx", "error", "tx", "error"]
    assert logs[2].summary.endswith("（重试 1）")
    assert logs[1].summary == "✕ 超时 50ms 未收到任何字节"


def test_echo_then_reply_and_echo_only():
    s, logs = mk(echo=True)
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.OK
    assert [e.kind for e in logs] == ["tx", "echo", "rx"]
    s, _ = mk(scenario=SimScenario.SILENT, echo=True)
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.ECHO_ONLY


def test_garbled():
    s, logs = mk(garble=True)
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.INVALID
    assert logs[1].kind == "error" and logs[1].raw


def test_chunked_reply():
    s, _ = mk(chunk_size=1)
    assert s.read_item(A, find_item(0x02010100)).decoded.text == "220.1 V"


def test_follow_frames():
    s, logs = mk()
    r = s.read_di(A, 0x04000403)
    assert r.outcome is Outcome.OK and r.decoded.text == "SIM-ASSET-0001"
    assert [e.kind for e in logs] == ["tx", "rx", "tx", "rx"]


def test_unknown_di_raw():
    s, _ = mk()
    assert s.read_di(A, 0x12345678).outcome is Outcome.ABNORMAL


def test_address_mismatch():
    s, _ = mk(reply_address="000099999999")
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.ADDRESS_MISMATCH


def test_read_address():
    s, _ = mk()
    r = s.read_address()
    assert r.outcome is Outcome.OK and r.address == A


def test_read_1997():
    s, _ = mk(scenario=SimScenario.METER_1997)
    s.transport.set_baudrate(1200)
    assert s.read_1997(A, PROBE_1997).decoded.text == "12345.67 kWh"


def test_transport_error_propagates():
    s, _ = mk(fail_after_writes=0)
    with pytest.raises(TransportError):
        s.read_item(A, find_item(0x02010100))


def test_reply_with_other_di_is_rejected():
    s, logs = mk(reply_di=0x02010100)
    r = s.read_item(A, find_item(0x02010200))
    assert r.outcome is Outcome.INVALID and r.decoded is None
    assert any("应答数据标识 02 01 01 00 与请求 02 01 02 00 不符" in e.summary for e in logs)


def test_echo_and_reply_in_one_read_does_not_wait_for_timeout():
    import time
    t = SimTransport(echo=True)
    t.open()
    s = Session(t, lambda e: None, Settings(timeout_s=1.0, inter_byte_s=0.5, retries=0))
    t0 = time.monotonic()
    r = s.read_item(A, find_item(0x02010100))
    assert r.outcome is Outcome.OK and time.monotonic() - t0 < 0.3 and r.elapsed_ms < 300


def test_read_address_rejects_bad_length_and_non_bcd():
    for data in (b"", b"\x78\x56\x34", bytes.fromhex("7856341200AB")):
        s, _ = mk(address_reply_data=data)
        r = s.read_address()
        assert r.outcome is Outcome.INVALID, data.hex()


def test_stop_event_aborts_waiting_quickly():
    import threading, time
    from dlt645_tester.session import StopRequested
    t = SimTransport(scenario=SimScenario.SILENT)
    t.open()
    stop = threading.Event()
    s = Session(t, lambda e: None, Settings(timeout_s=2.0, inter_byte_s=0.5, retries=1), stop)
    threading.Timer(0.1, stop.set).start()
    t0 = time.monotonic()
    with pytest.raises(StopRequested):
        s.read_item(A, find_item(0x02010100))
    assert time.monotonic() - t0 < 0.5


def test_receive_has_overall_cap_when_noise_never_stops():
    import time

    class Noisy(SimTransport):
        def read(self, timeout):
            time.sleep(0.01)
            return b"\x00"

    t = Noisy()
    t.open()
    s = Session(t, lambda e: None, Settings(timeout_s=0.1, inter_byte_s=0.05, retries=0))
    t0 = time.monotonic()
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.INVALID
    assert time.monotonic() - t0 < 2.0


def test_slow_logging_does_not_cause_false_timeout_645():
    """发送后的日志处理比应答超时还慢时，已到达的应答仍要被读到（曾误报超时）。"""
    import time
    from dlt645_tester.protocol.catalog import CHECK_ITEMS
    from dlt645_tester.session import Session, Settings, Outcome
    from dlt645_tester.transport.sim_transport import SimTransport
    t = SimTransport()
    t.open()
    s = Session(t, lambda e: time.sleep(0.05), Settings(timeout_s=0.01, inter_byte_s=0.05, retries=0))
    assert s.read_item("000012345678", CHECK_ITEMS[3]).outcome is Outcome.OK
