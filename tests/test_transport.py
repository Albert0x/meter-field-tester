import pytest
from dlt645_tester.protocol.frame import *
from dlt645_tester.transport.base import TransportError
from dlt645_tester.transport.serial_transport import SerialTransport, list_ports
from dlt645_tester.transport.sim_transport import SimTransport, SimScenario, GARBLE_BYTES

A = "000012345678"


def ask(t, req):
    t.write(req)
    return t.read(0.05)


def opened(**kw):
    t = SimTransport(**kw)
    t.open()
    return t


def test_three_phase_voltage():
    assert hexs(ask(opened(), build_read_2007(A, 0x02010100))) == \
        "FE FE FE FE 68 78 56 34 12 00 00 68 91 06 33 34 34 35 34 55 D4 16"


def test_single_phase_b_unsupported():
    f = parse_frame(ask(opened(scenario=SimScenario.SINGLE_PHASE_2007), build_read_2007(A, 0x02010200))).frame
    assert f.control == 0xD1 and f.data == b"\x02"


def test_meter_1997_needs_1200():
    t = opened(scenario=SimScenario.METER_1997)
    assert ask(t, build_read_1997(A, 0x9010)) == b""
    t.set_baudrate(1200)
    assert hexs(ask(t, build_read_1997(A, 0x9010))) == \
        "FE FE FE FE 68 78 56 34 12 00 00 68 81 06 43 C3 9A 78 56 34 0D 16"


def test_echo_and_chunks():
    req = build_read_2007(A, 0x02010100)
    t = opened(echo=True)
    assert ask(t, req).startswith(req)
    t = opened(chunk_size=1)
    t.write(req)
    assert len(t.read(0.05)) == 1


def test_garble_and_wrong_address():
    assert ask(opened(garble=True), build_read_2007(A, 0x02010100)) == GARBLE_BYTES
    assert ask(opened(), build_read_2007("000099999999", 0x02010100)) == b""


def test_follow_frames():
    t = opened()
    f1 = parse_frame(ask(t, build_read_2007(A, 0x04000403))).frame
    assert f1.control == 0xB1 and len(f1.data) == 4 + 16
    f2 = parse_frame(ask(t, build_read_follow_2007(A, 0x04000403, 1))).frame
    assert f2.control == 0x92 and f2.data[-1] == 1


def test_disconnect():
    with pytest.raises(TransportError):
        opened(fail_after_writes=0).write(b"\x00")


def test_serial_open_missing_port():
    assert isinstance(list_ports(), list)
    with pytest.raises(TransportError):
        SerialTransport("COM_DOES_NOT_EXIST").open()


def test_serial_open_failure_message_mentions_port_and_busy():
    with pytest.raises(TransportError, match="^无法打开 COM_DOES_NOT_EXIST"):
        SerialTransport("COM_DOES_NOT_EXIST").open()


class _FakeSerial:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.timeout_sets = 0
        self.is_open = True

    @property
    def timeout(self):
        return 0.05

    @timeout.setter
    def timeout(self, value):
        self.timeout_sets += 1

    def read(self, n):
        return self.chunks.pop(0) if self.chunks else b""

    @property
    def in_waiting(self):
        return 0


def test_serial_read_does_not_reconfigure_port():
    t = SerialTransport("COMX")
    fake = _FakeSerial([b"", b"\x68"])
    t._serial = fake
    assert t.read(0.2) == b"\x68"
    assert t.read(0.01) == b""
    assert fake.timeout_sets == 0
