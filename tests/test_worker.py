import pytest
from dlt645_tester.gui.worker import Worker
from dlt645_tester.checks import Verdict, CheckSummary
from dlt645_tester.transport.sim_transport import SimTransport

pytestmark = pytest.mark.usefixtures("qapp")


def collect(w):
    got = {"state": [], "finished": [], "log": []}
    w.port_state.connect(lambda ok, msg: got["state"].append((ok, msg)))
    w.finished.connect(got["finished"].append)
    w.log.connect(got["log"].append)
    return got


def test_open_and_check(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0)
    got = collect(w)
    w.open_port("SIM:THREE_PHASE_2007", 2400, 0.05, 0)
    assert got["state"][-1][0] is True and got["state"][-1][1].endswith("2400 8E1")
    w.run_check("12345678")
    s = got["finished"][-1]
    assert isinstance(s, CheckSummary) and s.verdict is Verdict.OK_2007
    assert list(tmp_path.glob("*.log")) and got["log"]


def test_disconnect_mid_check(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0)
    got = collect(w)
    w.attach_transport(SimTransport(fail_after_writes=2), 0.05, 0)
    w.run_check("000012345678")
    ok, msg = got["state"][-1]
    assert ok is False and msg.startswith("串口已断开")


def test_stop_pressed_as_soon_as_busy_is_honored(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0)
    got = collect(w)
    w.open_port("SIM:THREE_PHASE_2007", 2400, 0.05, 0)
    w.busy.connect(lambda busy: busy and w.stop())
    w.run_check("000012345678")
    assert got["finished"][-1].verdict is Verdict.STOPPED


def test_bad_address_text(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0)
    got = collect(w)
    w.open_port("SIM:THREE_PHASE_2007", 2400, 0.05, 0)
    w.run_check("12AB")
    assert got["finished"][-1].startswith("表号格式错误：")


def test_bad_di_text(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0)
    got = collect(w)
    w.open_port("SIM:THREE_PHASE_2007", 2400, 0.05, 0)
    w.read_di("000012345678", "0201")
    assert got["finished"][-1] == "数据标识格式错误：数据标识应为 4 字节（8 位十六进制）"
