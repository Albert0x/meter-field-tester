import threading

import pytest

from dlt645_tester.scan import SCAN_FORMATS, scan_comm, scan_slaves
from dlt645_tester.session import Outcome, Settings, StopRequested
from dlt645_tester.session_modbus import ModbusSession
from dlt645_tester.transport.base import FORMAT_8N1, SerialFormat
from dlt645_tester.transport.sim_modbus import SimModbusTransport


class Bus(SimModbusTransport):
    """总线上挂多台模拟表。"""
    def __init__(self, slaves, **kw):
        super().__init__(**kw)
        self.slaves = set(slaves)

    def _reply(self, data):
        if len(data) == 8 and data[0] in self.slaves:
            self.slave = data[0]
            return super()._reply(data)
        return b""


def session(t):
    t.open()
    return ModbusSession(t, lambda e: None, Settings(timeout_s=0.05, inter_byte_s=0.05, retries=2))


def test_scan_slaves_finds_all_and_restores_settings():
    mb = session(Bus({1, 5}))
    hits = []
    found = scan_slaves(mb, 1, 6, 3, 0, hits.append, threading.Event())
    assert [h.slave for h in found] == [1, 5] == [h.slave for h in hits]
    assert found[0].baud == 9600 and found[0].fmt == "8N1"
    assert mb.settings.retries == 2 and mb.settings.timeout_s == 0.05


def test_exception_reply_counts_as_found():
    mb = session(Bus({3}))
    found = scan_slaves(mb, 1, 4, 3, 5000, lambda h: None, threading.Event())
    assert found[0].slave == 3 and found[0].outcome is Outcome.ABNORMAL and "在线" in found[0].detail


def test_scan_slaves_bad_range():
    with pytest.raises(ValueError):
        scan_slaves(session(Bus({1})), 5, 2, 3, 0, lambda h: None, threading.Event())


def test_scan_comm_switches_to_found_combo():
    mb = session(Bus({7}, meter_baud=19200, meter_format=SerialFormat.parse("8E1")))
    hit = scan_comm(mb, 7, 3, 0, lambda h: None, threading.Event())
    assert (hit.baud, hit.fmt) == (19200, "8E1")
    assert mb.transport.baudrate == 19200 and str(mb.transport.serial_format) == "8E1"


def test_scan_comm_restores_when_not_found():
    mb = session(Bus({7}))
    mb.transport.set_baudrate(4800)
    assert scan_comm(mb, 8, 3, 0, lambda h: None, threading.Event()) is None
    assert mb.transport.baudrate == 4800 and mb.transport.serial_format == FORMAT_8N1


def test_scan_ignores_reply_from_different_station():
    mb = session(SimModbusTransport(reply_slave=9, baudrate=4800))
    hits = []
    assert scan_comm(mb, 1, 3, 0, hits.append, threading.Event()) is None
    assert mb.transport.baudrate == 4800
    mb.transport.set_baudrate(9600)
    assert scan_slaves(mb, 1, 1, 3, 0, hits.append, threading.Event()) == []
    assert hits == []


def test_scan_comm_stop_restores():
    mb = session(Bus({7}))
    ev = threading.Event()
    ev.set()
    with pytest.raises(StopRequested):
        scan_comm(mb, 8, 3, 0, lambda h: None, ev)
    assert mb.transport.baudrate == 9600 and mb.settings.retries == 2


def test_formats_try_8n1_first():
    assert str(SCAN_FORMATS[0]) == "8N1" and len(SCAN_FORMATS) == 4
