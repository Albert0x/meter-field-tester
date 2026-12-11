"""界面工作对象：放在 QThread 中执行全部串口 I/O，通过信号把结果交给界面（设计 §5.10）。"""
from __future__ import annotations

import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot

from ..checks import CheckRow, RowStatus, run_check, scan_baud
from ..profile_run import run_profile
from ..protocol.profile import Profile
from ..scan import ScanHit, scan_comm, scan_slaves
from ..logformat import FileLog
from ..protocol.catalog import find_item, format_di, parse_di_text
from ..protocol.frame import normalize_address
from ..protocol.modbus.decode import DTYPES, ModbusPoint
from ..protocol.modbus.frame import MAX_READ_COUNT, register_ref
from ..session import LogEntry, Outcome, Session, Settings, StopRequested
from ..session_modbus import ModbusSession
from ..transport.base import SerialFormat, Transport, TransportError
from ..transport.serial_transport import SerialTransport
from ..transport.sim_modbus import SimModbusTransport
from ..transport.sim_transport import SimScenario, SimTransport

__all__ = ["SIM_PREFIX", "MODBUS_SIM_ID", "RAW_DTYPE", "Worker", "parse_register_address"]

SIM_PREFIX = "SIM:"
MODBUS_SIM_ID = "SIM:MODBUS"   # 模拟 Modbus 电表（站号 1，9600 8N1）
RAW_DTYPE = "raw"              # Modbus 原始读取（不解码，按寄存器显示）
INTER_BYTE_S = 0.5

_STATUS = {
    Outcome.OK: RowStatus.PASS,
    Outcome.ABNORMAL: RowStatus.UNSUPPORTED,
    Outcome.ADDRESS_MISMATCH: RowStatus.WARN,
}


def parse_register_address(text: str) -> int:
    """寄存器地址：十进制，或 0x 开头的十六进制；均为 0 基协议地址。"""
    s = text.strip()
    try:
        value = int(s[2:], 16) if s[:2].lower() == "0x" else int(s, 10)
    except ValueError:
        raise ValueError(f"寄存器地址应为十进制或 0x 开头的十六进制，收到「{text}」") from None
    if not 0 <= value <= 0xFFFF:
        raise ValueError("寄存器地址应为 0–65535")
    return value


class Worker(QObject):
    log = Signal(object)
    row = Signal(object)
    finished = Signal(object)
    address_found = Signal(str)
    baud_changed = Signal(int)
    port_state = Signal(bool, str)
    busy = Signal(bool)
    format_changed = Signal(str)
    explore_chunk = Signal(int, object, str)   # 起始地址, 寄存器字节（失败为 None）, 失败原因

    def __init__(self, logs_dir: Path, sim_delay: float = 0.08):
        super().__init__()
        self.logs_dir = Path(logs_dir)
        self.sim_delay = sim_delay
        self.stop_event = threading.Event()
        self._shutdown = False
        self._transport: Transport | None = None
        self._session: Session | None = None
        self._mb_session: ModbusSession | None = None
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
        self._transport = self._session = self._mb_session = self._file_log = None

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
        settings = Settings(timeout_s, INTER_BYTE_S, retries)   # 两个协议的会话共用同一份设置
        self._session = Session(transport, self._emit_log, settings, self.stop_event)
        self._mb_session = ModbusSession(transport, self._emit_log, settings, self.stop_event)
        self._session.info(f"已打开 {transport.describe()}，日志文件 {self._file_log.path}")
        self.port_state.emit(True, transport.describe())

    @Slot(str, int, float, int, str)
    def open_port(self, port_id: str, baud: int, timeout_s: float, retries: int, fmt_text: str = "8E1") -> None:
        try:
            fmt = SerialFormat.parse(fmt_text)
        except ValueError as exc:
            self.port_state.emit(False, f"无法打开：{exc}")
            return
        if port_id == MODBUS_SIM_ID:
            transport: Transport = SimModbusTransport(baudrate=baud, fmt=fmt, delay=self.sim_delay)
        elif port_id.startswith(SIM_PREFIX):
            scenario = SimScenario[port_id[len(SIM_PREFIX):]]
            transport = SimTransport(scenario, baudrate=baud, fmt=fmt, delay=self.sim_delay)
        else:
            transport = SerialTransport(port_id, baud, fmt)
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

    @Slot(str)
    def set_format(self, fmt_text: str) -> None:
        if self._transport is None:
            return
        fmt = SerialFormat.parse(fmt_text)

        def job() -> None:
            self._transport.set_format(fmt)
            self._session.info(f"串口格式改为 {fmt}")
            self.port_state.emit(True, self._transport.describe())

        self._run(job)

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

    @Slot(object)
    def read_modbus(self, params: dict) -> None:
        """params：slave, func, address(文本), dtype（DTYPES 之一或 RAW_DTYPE）, count, order, scale(文本)。"""
        try:
            slave = int(params["slave"])
            func = int(params["func"])
            address = parse_register_address(str(params["address"]))
            dtype = str(params["dtype"])
            if dtype == RAW_DTYPE:
                count = int(params["count"])
                if not 1 <= count <= MAX_READ_COUNT:
                    raise ValueError(f"寄存器数量应为 1–{MAX_READ_COUNT}")
                point = None
            else:
                if dtype not in DTYPES:
                    raise ValueError(f"未知数据类型 {dtype}")
                try:
                    scale = float(str(params["scale"]).strip() or "1")
                except ValueError:
                    raise ValueError(f"倍率应为数字，收到「{params['scale']}」") from None
                ref = register_ref(func, address)
                point = ModbusPoint(f"{ref} {dtype}", func, address, dtype, str(params["order"]), scale)
        except (KeyError, ValueError) as exc:
            self.finished.emit(f"Modbus 参数错误：{exc}")
            return

        def job() -> None:
            if point is None:
                r = self._mb_session.read_registers(slave, func, address, count)
                name = f"站号{slave} {register_ref(func, address)}×{count}"
                key = f"mb:{slave}:{func}:{address}:raw{count}"
            else:
                r = self._mb_session.read_point(slave, point)
                name = f"站号{slave} {point.name} {point.order}"
                if point.scale != 1:
                    name += f" ×{point.scale:g}"
                key = f"mb:{slave}:{func}:{address}:{point.dtype}:{point.order}:{point.scale:g}"
            is_ok = r.outcome is Outcome.OK
            value = r.decoded.text if is_ok else "—"
            status = _STATUS.get(r.outcome, RowStatus.FAIL)
            self.row.emit(CheckRow(key, "Modbus 读取", name, value, status, "" if is_ok else r.hint))
            self.finished.emit(f"读取「{name}」：{value if is_ok else r.hint}")

        self._run(job)

    # --- Modbus 扫描 ---
    def _hit_row(self, hit: ScanHit) -> None:
        self.row.emit(CheckRow(f"scan:{hit.slave}", "扫描结果", f"站号 {hit.slave}", f"{hit.baud} {hit.fmt}",
                               RowStatus.FOUND, hit.detail))

    @Slot(object)
    def scan_slaves(self, params: dict) -> None:
        """params：first, last, func, address(文本)。"""
        try:
            first, last, func = int(params["first"]), int(params["last"]), int(params["func"])
            address = parse_register_address(str(params["address"]))
            if not 1 <= first <= last <= 247:
                raise ValueError("站号范围应在 1–247 之间且起始不大于结束")
        except (KeyError, ValueError) as exc:
            self.finished.emit(f"Modbus 参数错误：{exc}")
            return

        def job() -> None:
            hits = scan_slaves(self._mb_session, first, last, func, address, self._hit_row, self.stop_event)
            if hits:
                self.finished.emit(f"扫描完成：发现 {len(hits)} 台设备，站号 " + "、".join(str(h.slave) for h in hits))
            else:
                self.finished.emit("扫描完成：未发现设备（可点「扫通讯参数」换波特率/格式再试）")

        self._run(job)

    @Slot(object)
    def scan_comm(self, params: dict) -> None:
        """params：slave, func, address(文本)。"""
        try:
            slave, func = int(params["slave"]), int(params["func"])
            address = parse_register_address(str(params["address"]))
        except (KeyError, ValueError) as exc:
            self.finished.emit(f"Modbus 参数错误：{exc}")
            return

        def job() -> None:
            try:
                hit = scan_comm(self._mb_session, slave, func, address, self._hit_row, self.stop_event)
            finally:   # 无论找到、失败还是停止，界面都要同步到传输层实际的参数
                self.baud_changed.emit(self._transport.baudrate)
                self.format_changed.emit(str(self._transport.serial_format))
                self.port_state.emit(True, self._transport.describe())
            if hit:
                self.finished.emit(f"站号 {slave} 通讯参数为 {hit.baud} {hit.fmt}，已切换")
            else:
                self.finished.emit(f"站号 {slave} 所有波特率/格式均无有效应答")

        self._run(job)

    # --- 寄存器探查 ---
    @Slot(object)
    def explore(self, params: dict) -> None:
        """params：slave, func, start(文本), total, chunk。按块读取，每块结果经 explore_chunk 发给界面。"""
        try:
            slave, func = int(params["slave"]), int(params["func"])
            start = parse_register_address(str(params["start"]))
            total, chunk = int(params["total"]), int(params["chunk"])
            if not 1 <= chunk <= MAX_READ_COUNT:
                raise ValueError(f"每次读取个数应为 1–{MAX_READ_COUNT}")
            if total < 1 or start + total > 0x10000:
                raise ValueError("读取范围超出 0–65535")
        except (KeyError, ValueError) as exc:
            self.finished.emit(f"Modbus 参数错误：{exc}")
            return

        def job() -> None:
            ok = failed = 0
            for block in range(start, start + total, chunk):
                if self.stop_event.is_set():
                    raise StopRequested()
                count = min(chunk, start + total - block)
                r = self._mb_session.read_registers(slave, func, block, count)
                if r.outcome is Outcome.OK:
                    ok += 1
                    self.explore_chunk.emit(block, r.payload, "")
                else:
                    failed += 1
                    self.explore_chunk.emit(block, None, f"{r.outcome.value}：{r.hint}（{count} 个寄存器）")
            self.finished.emit(f"寄存器探查完成：成功 {ok} 块，失败 {failed} 块")

        self._run(job)

    # --- 按模板读取 ---
    @Slot(object, str)
    def run_profile(self, profile: Profile, target_text: str) -> None:
        """target_text：645 为表号（可空，空则先读通信地址）；Modbus 为站号。"""
        if profile.protocol == "645":
            ok, address = self._address(target_text, required=False)
            if not ok:
                return
        else:
            address = target_text.strip()

        def job() -> None:
            target = address
            if profile.protocol == "645" and target is None:
                r = self._session.read_address()
                if r.outcome is not Outcome.OK:
                    self.finished.emit(f"读表号失败：{r.hint}（多表总线请手动输入表号）")
                    return
                target = r.address
                self.address_found.emit(target)
            report = run_profile(profile, target=target, comm=self._transport.describe(), on_row=self.row.emit,
                                 stop_event=self.stop_event, session=self._session, mb=self._mb_session)
            self.finished.emit(report)

        self._run(job)
