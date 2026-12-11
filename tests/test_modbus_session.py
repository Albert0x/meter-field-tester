import threading

import pytest

from dlt645_tester.protocol.modbus.decode import ModbusPoint
from dlt645_tester.protocol.modbus.frame import build_read
from dlt645_tester.session import Outcome, Settings, StopRequested
from dlt645_tester.session_modbus import ModbusSession
from dlt645_tester.transport.base import FORMAT_8E1, FORMAT_8N1
from dlt645_tester.transport.sim_modbus import SimModbusTransport
from dlt645_tester.transport.sim_transport import SimTransport

UA = ModbusPoint("Ua", 3, 0, "f32", "ABCD", 1, "V")


def make(**kw):
    t = SimModbusTransport(**kw)
    t.open()
    logs = []
    s = ModbusSession(t, logs.append, Settings(timeout_s=0.1, inter_byte_s=0.05, retries=0))
    return s, logs, t


def test_read_point_ok():
    s, logs, _ = make()
    r = s.read_point(1, UA)
    assert r.outcome is Outcome.OK and r.decoded.text == "220.1 V" and r.address == "1"
    assert [e.kind for e in logs] == ["tx", "rx"] and "220.1 V" in logs[-1].summary
    assert "40001" in logs[0].summary


def test_read_registers_raw_and_input():
    s, _, _ = make()
    r = s.read_registers(1, 4, 0, 3)
    assert r.outcome is Outcome.OK and r.decoded.text.startswith("[0]=0899H(2201)")
    assert s.read_point(1, ModbusPoint("CT", 3, 257)).decoded.value == 80


def test_exception_illegal_address():
    s, logs, _ = make()
    r = s.read_registers(1, 3, 1000, 2)
    assert r.outcome is Outcome.ABNORMAL and r.err == 2 and "非法数据地址" in r.hint
    assert logs[-1].kind == "abnormal"


def test_no_response_wrong_slave_and_retry():
    s, logs, _ = make()
    s.settings.retries = 1
    r = s.read_point(2, UA)
    assert r.outcome is Outcome.NO_RESPONSE and "站号" in r.hint
    assert [e.kind for e in logs].count("tx") == 2


def test_wrong_format_or_baud_no_reply():
    s, _, t = make()
    t.set_format(FORMAT_8E1)
    assert s.read_point(1, UA).outcome is Outcome.NO_RESPONSE
    t.set_format(FORMAT_8N1)
    t.set_baudrate(4800)
    assert s.read_point(1, UA).outcome is Outcome.NO_RESPONSE


def test_echo_is_skipped():
    s, logs, _ = make(echo=True, chunk_size=3)
    r = s.read_point(1, UA)
    assert r.outcome is Outcome.OK and "echo" in [e.kind for e in logs]


def test_echo_only():
    s, _, _ = make(echo=True, silent=True)
    assert s.read_point(1, UA).outcome is Outcome.ECHO_ONLY


def test_slave_mismatch():
    s, _, _ = make(reply_slave=9)
    r = s.read_point(1, UA)
    assert r.outcome is Outcome.ADDRESS_MISMATCH and r.address == "9"


def test_crc_error_and_garble():
    s, logs, _ = make(corrupt_crc=True)
    assert s.read_point(1, UA).outcome is Outcome.INVALID and "CRC" in logs[-1].summary
    s, _, _ = make(garble=True)
    assert s.read_point(1, UA).outcome is Outcome.INVALID


def test_chunked_reply():
    s, _, _ = make(chunk_size=1, delay=0.01)
    assert s.read_point(1, UA).decoded.text == "220.1 V"


def test_incomplete_reply():
    class Truncated(SimModbusTransport):
        def _reply(self, data):
            return super()._reply(data)[:5]
    t = Truncated()
    t.open()
    s = ModbusSession(t, lambda e: None, Settings(0.1, 0.05, 0))
    assert s.read_point(1, UA).outcome is Outcome.INCOMPLETE


def test_stop_requested():
    ev = threading.Event()
    ev.set()
    t = SimModbusTransport()
    t.open()
    with pytest.raises(StopRequested):
        ModbusSession(t, lambda e: None, Settings(0.1, 0.05, 0), ev).read_point(1, UA)


def test_645_sim_ignores_modbus_and_8n1():
    t = SimTransport(fmt=FORMAT_8N1)
    t.open()
    t.write(build_read(1, 3, 0, 2))
    assert t.read(0.05) == b""
    assert "8N1" in t.describe()


def test_slow_logging_does_not_cause_false_timeout():
    """发送后的日志处理比应答超时还慢时，已到达的应答仍要被读到（曾误报超时）。"""
    import time
    t = SimModbusTransport()
    t.open()
    s = ModbusSession(t, lambda e: time.sleep(0.05), Settings(timeout_s=0.01, inter_byte_s=0.05, retries=0))
    assert s.read_point(1, UA).outcome is Outcome.OK
