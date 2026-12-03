"""界面工作对象：放在 QThread 中执行全部串口 I/O，通过信号把结果交给界面（设计 §5.10）。"""
from __future__ import annotations

import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot

from ..checks import CheckRow, RowStatus, run_check, scan_baud
from ..logformat import FileLog
from ..protocol.catalog import find_item, format_di, parse_di_text
from ..protocol.frame import normalize_address
from ..session import LogEntry, Outcome, Session, Settings, StopRequested
from ..transport.base import Transport, TransportError
from ..transport.serial_transport import SerialTransport
from ..transport.sim_transport import SimScenario, SimTransport

__all__ = ["SIM_PREFIX", "Worker"]

SIM_PREFIX = "SIM:"
INTER_BYTE_S = 0.5

_STATUS = {
    Outcome.OK: RowStatus.PASS,
    Outcome.ABNORMAL: RowStatus.UNSUPPORTED,
    Outcome.ADDRESS_MISMATCH: RowStatus.WARN,
}


class Worker(QObject):
    log = Signal(object)
    row = Signal(object)
    finished = Signal(object)
    address_found = Signal(str)
    baud_changed = Signal(int)
    port_state = Signal(bool, str)
    busy = Signal(bool)

    def __init__(self, logs_dir: Path, sim_delay: float = 0.08):
        super().__init__()
        self.logs_dir = Path(logs_dir)
        self.sim_delay = sim_delay
        self.stop_event = threading.Event()
        self._shutdown = False
        self._transport: Transport | None = None
        self._session: Session | None = None
        self._file_log: FileLog | None = None

    def stop(self) -> None:
        """在界面线程直接调用：正在进行的等待会在约 50ms 内中止。"""
        self.stop_event.set()

    def request_shutdown(self) -> None:
        """关闭窗口时在界面线程直接调用：中止当前操作，并跳过所有已排队、尚未开始的操作。"""
        self._shutdown = True
        self.stop_event.set()

    # --- 串口 ---
    def _emit_log(self, entry: LogEntry) -> None:
        if self._file_log is not None:
            self._file_log.write(entry)
        self.log.emit(entry)

    def _close(self) -> None:
        if self._transport is not None:
            try:
                self._transport.close()
            except TransportError:
                pass
        if self._file_log is not None:
            self._file_log.close()
        self._transport = self._session = self._file_log = None

    def attach_transport(self, transport: Transport, timeout_s: float, retries: int) -> None:
        self._close()
        try:
            transport.open()
        except TransportError as exc:
            self.port_state.emit(False, str(exc))
            return
        try:
            self._file_log = FileLog(self.logs_dir)
        except OSError as exc:
            transport.close()
            self.port_state.emit(False, f"无法创建日志文件（{self.logs_dir}）：{exc}")
            return
        self._transport = transport
        self._session = Session(transport, self._emit_log, Settings(timeout_s, INTER_BYTE_S, retries),
                                self.stop_event)
        self._session.info(f"已打开 {transport.describe()}，日志文件 {self._file_log.path}")
        self.port_state.emit(True, transport.describe())

    @Slot(str, int, float, int)
    def open_port(self, port_id: str, baud: int, timeout_s: float, retries: int) -> None:
        if port_id.startswith(SIM_PREFIX):
            scenario = SimScenario[port_id[len(SIM_PREFIX):]]
            transport: Transport = SimTransport(scenario, baudrate=baud, delay=self.sim_delay)
        else:
            transport = SerialTransport(port_id, baud)
        self.attach_transport(transport, timeout_s, retries)

    @Slot()
    def close_port(self) -> None:
        if self._session is not None:
            self._session.info("已关闭串口")
        self._close()
        self.port_state.emit(False, "串口已关闭")

    @Slot(float, int)
    def apply_settings(self, timeout_s: float, retries: int) -> None:
        if self._session is not None:
            self._session.settings.timeout_s = timeout_s
            self._session.settings.retries = retries

    @Slot(int)
    def set_baud(self, baud: int) -> None:
        if self._transport is None:
            return
        self._run(lambda: self._change_baud(baud))

    def _change_baud(self, baud: int) -> None:
        self._transport.set_baudrate(baud)
        self._session.info(f"波特率改为 {baud} bps")
        self.port_state.emit(True, self._transport.describe())

    # --- 操作 ---
    def _run(self, job: Callable[[], None]) -> None:
        if self._shutdown:
            return
        if self._session is None:
            self.finished.emit("串口未打开")
            return
        # 先清除停止标志再通知界面「忙」：界面收到「忙」后才启用停止按钮，此后的点击不会被清掉
        self.stop_event.clear()
        self.busy.emit(True)
        try:
            job()
        except StopRequested:
            self.finished.emit("已停止")
        except TransportError as exc:
            self._emit_log(LogEntry(datetime.now(), "error", f"✕ 串口已断开：{exc}"))
            self._close()
            self.port_state.emit(False, f"串口已断开：{exc}")
        except Exception as exc:  # 兜底：任何意外错误都要告诉用户，而不是让界面停在「检查中…」
            self._emit_log(LogEntry(datetime.now(), "error", f"✕ 程序内部错误：{exc!r}",
                                    note=traceback.format_exc()))
            self.finished.emit(f"程序内部错误：{exc}")
        finally:
            self.busy.emit(False)

    def _address(self, text: str, required: bool) -> tuple[bool, str | None]:
        if not text.strip() and not required:
            return True, None
        try:
            return True, normalize_address(text)
        except ValueError as exc:
            self.finished.emit(f"表号格式错误：{exc}")
            return False, None

    @Slot(str)
    def run_check(self, address_text: str) -> None:
        ok, address = self._address(address_text, required=False)
        if not ok:
            return

        def job() -> None:
            summary = run_check(self._session, address, self.row.emit, self.stop_event)
            if summary.address:
                self.address_found.emit(summary.address)
            self.finished.emit(summary)

        self._run(job)

    @Slot()
    def read_address(self) -> None:
        def job() -> None:
            r = self._session.read_address()
            if r.outcome is Outcome.OK:
                self.address_found.emit(r.address)
                self.finished.emit(f"表号：{r.address}")
            else:
                self.finished.emit(f"读表号失败：{r.hint}")

        self._run(job)

    @Slot(str, str)
    def read_di(self, address_text: str, di_text: str) -> None:
        ok, address = self._address(address_text, required=True)
        if not ok:
            return
        try:
            di = parse_di_text(di_text)
        except ValueError as exc:
            self.finished.emit(f"数据标识格式错误：{exc}")
            return

        def job() -> None:
            r = self._session.read_di(address, di)
            item = find_item(di)
            name = item.name if item else format_di(di)
            is_ok = r.outcome is Outcome.OK
            value = r.decoded.text if is_ok else "—"
            status = _STATUS.get(r.outcome, RowStatus.FAIL)
            self.row.emit(CheckRow(f"manual:{di:08X}", "手动读取", name, value, status,
                                   "" if is_ok else r.hint))
            self.finished.emit(f"读取「{name}」：{value if is_ok else r.hint}")

        self._run(job)

    @Slot(str)
    def scan_baud(self, address_text: str) -> None:
        ok, address = self._address(address_text, required=False)
        if not ok:
            return

        def job() -> None:
            baud = scan_baud(self._session, address)
            if baud:
                self.baud_changed.emit(baud)
                self.port_state.emit(True, self._transport.describe())
                self.finished.emit(f"已切换到 {baud} bps")
            else:
                self.finished.emit("所有波特率均无有效应答")

        self._run(job)
