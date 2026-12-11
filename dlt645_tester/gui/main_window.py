"""主窗口（设计 §5.8）。串口 I/O 全部在 Worker 线程中，界面只经信号与之交互。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMetaObject, QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton, QSpinBox, QSplitter,
    QVBoxLayout, QWidget,
)

from ..checks import CheckSummary, Verdict, initial_rows
from ..protocol.catalog import CHECK_ITEMS, MANUAL_ITEMS, format_di
from ..protocol.frame import normalize_address
from ..session import LogEntry
from ..transport.serial_transport import list_ports
from ..transport.sim_transport import SimScenario
from .data_view import DataView
from .log_view import LogView
from .worker import SIM_PREFIX, Worker

__all__ = ["MainWindow"]

TITLE = "DL/T 645-2007 电表测试工具"
BAUDS = (600, 1200, 2400, 4800, 9600, 19200)
BANNER_STYLES = {
    Verdict.OK_2007: ("#E8F5E9", "#1B5E20"),
    Verdict.ONLY_1997: ("#FFF3E0", "#E65100"),
    Verdict.BAD_COMM: ("#FFF3E0", "#E65100"),
    Verdict.NO_RESPONSE: ("#FFEBEE", "#B71C1C"),
    Verdict.ADDRESS_FAILED: ("#FFEBEE", "#B71C1C"),
    Verdict.STOPPED: ("#EEEEEE", "#424242"),
}
NEUTRAL = ("#ECEFF1", "#37474F")
ERROR = ("#FFEBEE", "#B71C1C")
RX_KINDS = {"rx", "abnormal", "echo", "error"}
PORT_POLL_MS = 1500  # 串口关闭时自动扫描串口列表的间隔（插拔 USB 转 485 后无需手点「刷新」）
ERROR_PREFIXES = ("表号格式错误", "数据标识格式错误", "程序内部错误")


class MainWindow(QMainWindow):
    request_open = Signal(str, int, float, int)
    request_close = Signal()
    request_settings = Signal(float, int)
    request_baud = Signal(int)
    request_check = Signal(str)
    request_read_address = Signal()
    request_read_di = Signal(str, str)
    request_scan = Signal(str)

    def __init__(self, logs_dir: Path, settings: QSettings | None = None, sim_delay: float = 0.08):
        super().__init__()
        self.settings = settings or QSettings("dlt645-tester", "dlt645-tester")
        self.port_open = False
        self._busy = False
        self._echo_warned = False
        self._sent = 0
        self._received = 0
        self._port_desc = "未打开"
        self._real_ports: tuple[tuple[str, str], ...] | None = None  # 上次扫描到的真实串口

        self.setWindowTitle(TITLE)
        self.resize(1280, 800)
        self._build_ui()

        self.worker = Worker(logs_dir, sim_delay)
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self._connect()
        self.thread.start()

        self._refresh_ports()
        self._load_settings()
        self._set_banner("就绪：选择串口（或模拟电表）后点「打开串口」", NEUTRAL)
        self._update_enabled()
        self._update_status()

        self._port_timer = QTimer(self)
        self._port_timer.timeout.connect(self._poll_ports)
        self._port_timer.start(PORT_POLL_MS)

    # --- 界面 ---
    def _build_ui(self) -> None:
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(280)
        self.refresh_button = QPushButton("刷新")
        self.baud_combo = QComboBox()
        self.baud_combo.addItems([str(b) for b in BAUDS])
        self.baud_combo.setCurrentText("2400")
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(100, 10000)
        self.timeout_spin.setSingleStep(100)
        self.timeout_spin.setValue(1000)
        self.timeout_spin.setSuffix(" ms")
        self.retries_spin = QSpinBox()
        self.retries_spin.setRange(0, 5)
        self.retries_spin.setValue(1)
        self.open_button = QPushButton("打开串口")
        self.state_label = QLabel()

        row1 = QHBoxLayout()
        for widget in (QLabel("串口"), self.port_combo, self.refresh_button, QLabel("波特率"),
                       self.baud_combo, QLabel("8E1"), QLabel("超时"), self.timeout_spin,
                       QLabel("重试"), self.retries_spin, self.open_button, self.state_label):
            row1.addWidget(widget)
        row1.addStretch(1)

        self.address_edit = QLineEdit()
        self.address_edit.setPlaceholderText("12 位表号（多表总线必填；单表可留空自动读取）")
        self.address_edit.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9 ]{0,16}")))
        self.address_edit.setMinimumWidth(260)
        self.auto_address_button = QPushButton("自动读表号(单表)")
        self.check_button = QPushButton("一键检查")
        self.stop_button = QPushButton("停止")
        self.scan_button = QPushButton("试波特率")

        row2 = QHBoxLayout()
        for widget in (QLabel("表号"), self.address_edit, self.auto_address_button, self.check_button,
                       self.stop_button, self.scan_button):
            row2.addWidget(widget)
        row2.addStretch(1)

        self.data_view = DataView()
        self.data_view.reset_rows(initial_rows())
        self.di_edit = QLineEdit()
        self.di_edit.setPlaceholderText("如 02 01 01 00")
        self.di_edit.setMaximumWidth(140)
        self.di_combo = QComboBox()
        self.di_combo.addItem("常用项…", None)
        for item in CHECK_ITEMS + MANUAL_ITEMS:
            self.di_combo.addItem(f"{format_di(item.di)} {item.name}", item.di)
        self.read_button = QPushButton("读取")

        manual = QHBoxLayout()
        for widget in (QLabel("手动读取 DI"), self.di_edit, self.di_combo, self.read_button):
            manual.addWidget(widget)
        manual.addStretch(1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.data_view)
        left_layout.addLayout(manual)

        self.log_view = LogView()
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(self.log_view)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([520, 760])

        self.banner = QLabel()
        self.banner.setWordWrap(True)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addLayout(row1)
        layout.addLayout(row2)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.banner)
        self.setCentralWidget(central)

        self.status_label = QLabel()
        self.statusBar().addPermanentWidget(self.status_label)

    def _connect(self) -> None:
        w = self.worker
        self.request_open.connect(w.open_port)
        self.request_close.connect(w.close_port)
        self.request_settings.connect(w.apply_settings)
        self.request_baud.connect(w.set_baud)
        self.request_check.connect(w.run_check)
        self.request_read_address.connect(w.read_address)
        self.request_read_di.connect(w.read_di)
        self.request_scan.connect(w.scan_baud)

        w.log.connect(self._on_log)
        w.row.connect(self.data_view.update_row)
        w.finished.connect(self._on_finished)
        w.address_found.connect(self.address_edit.setText)
        w.baud_changed.connect(self._on_baud_changed)
        w.port_state.connect(self._on_port_state)
        w.busy.connect(self._on_busy)

        self.refresh_button.clicked.connect(self._refresh_ports)
        self.open_button.clicked.connect(self._on_open_clicked)
        self.address_edit.editingFinished.connect(self._normalize_address_field)
        self.auto_address_button.clicked.connect(self.request_read_address.emit)
        self.check_button.clicked.connect(self._on_check)
        # 必须在界面线程直接调用：若直接连到 worker.stop，会排队到正忙的工作线程，检查结束后才执行
        self.stop_button.clicked.connect(self._on_stop)
        self.scan_button.clicked.connect(lambda: self.request_scan.emit(self.address_edit.text()))
        self.read_button.clicked.connect(
            lambda: self.request_read_di.emit(self.address_edit.text(), self.di_edit.text()))
        self.di_combo.activated.connect(self._on_di_chosen)
        self.baud_combo.currentTextChanged.connect(self._on_baud_selected)
        self.timeout_spin.valueChanged.connect(self._emit_settings)
        self.retries_spin.valueChanged.connect(self._emit_settings)

    # --- 槽 ---
    def _refresh_ports(self) -> None:
        """重建串口列表。保留当前选择；新插入真实串口且当前选的是模拟电表或为空时，自动切到新串口。"""
        real = tuple(list_ports())
        if real == self._real_ports:
            return  # 列表没变就不重建，避免打断用户的选择
        previous = {device for device, _ in self._real_ports or ()}
        arrived = [device for device, _ in real if device not in previous]
        current = self.port_combo.currentData()
        self._real_ports = real

        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        for device, description in real:
            self.port_combo.addItem(description, device)
        for scenario in SimScenario:
            self.port_combo.addItem(f"模拟电表（演示）- {scenario.value}", f"{SIM_PREFIX}{scenario.name}")
        self.port_combo.blockSignals(False)

        is_sim_or_empty = not current or str(current).startswith(SIM_PREFIX)
        if arrived and is_sim_or_empty:
            target = arrived[0]
        else:
            target = current
        index = self.port_combo.findData(target)
        self.port_combo.setCurrentIndex(index if index >= 0 else 0)  # 原串口被拔掉时回到第一项

    def _poll_ports(self) -> None:
        # 只在串口关闭、空闲、下拉框未展开时扫描
        if self.port_open or self._busy or self.port_combo.view().isVisible():
            return
        self._refresh_ports()

    def _on_open_clicked(self) -> None:
        if self.port_open:
            self.request_close.emit()
            return
        port_id = self.port_combo.currentData()
        if not port_id:
            self.statusBar().showMessage("请先选择串口", 5000)
            return
        self.request_open.emit(port_id, int(self.baud_combo.currentText()),
                               self.timeout_spin.value() / 1000, self.retries_spin.value())

    def _normalize_address_field(self) -> None:
        text = self.address_edit.text()
        if text.strip():
            try:
                self.address_edit.setText(normalize_address(text))
            except ValueError:
                pass

    def _on_check(self) -> None:
        text = self.address_edit.text()
        if text.strip():
            try:
                normalize_address(text)
            except ValueError as exc:  # 在清空结果之前就拦下，避免横幅停在「检查中…」
                self._set_banner(f"表号格式错误：{exc}", ERROR)
                return
        self.data_view.reset_rows(initial_rows())
        self._set_banner("检查中…", NEUTRAL)
        self.request_check.emit(self.address_edit.text())

    def _on_stop(self) -> None:
        self.worker.stop()
        self.statusBar().showMessage("正在停止：当前这一帧收完或超时后停止", 5000)

    def _on_di_chosen(self, index: int) -> None:
        di = self.di_combo.itemData(index)
        if di is not None:
            self.di_edit.setText(format_di(di))

    def _on_baud_selected(self, text: str) -> None:
        if self.port_open and text:
            self.request_baud.emit(int(text))

    def _emit_settings(self) -> None:
        self.request_settings.emit(self.timeout_spin.value() / 1000, self.retries_spin.value())

    def _on_baud_changed(self, baud: int) -> None:
        self.baud_combo.blockSignals(True)
        self.baud_combo.setCurrentText(str(baud))
        self.baud_combo.blockSignals(False)

    def _on_port_state(self, opened: bool, message: str) -> None:
        newly_opened = opened and not self.port_open
        self.port_open = opened
        self.open_button.setText("关闭串口" if opened else "打开串口")
        if opened:
            self.state_label.setText("● 已打开")
            self.state_label.setStyleSheet("color: #2E7D32;")
            if newly_opened:
                # 新打开（而非仅改波特率）：清掉上一块表的结论、结果和字节计数，避免误读
                self._sent = self._received = 0
                self._echo_warned = False
                self.data_view.reset_rows(initial_rows())
                self._set_banner(f"已打开 {message}：输入表号后点「一键检查」（单表可留空，自动读表号）", NEUTRAL)
            self._port_desc = message
        else:
            self.state_label.setText("● 未打开")
            self.state_label.setStyleSheet("color: #757575;")
            self._port_desc = "未打开"
            if message.startswith(("串口已断开", "无法打开")):
                self._set_banner(message, ERROR)
            self.statusBar().showMessage(message, 10000)
        self._update_enabled()
        self._update_status()

    def _on_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_enabled()

    def _on_log(self, entry: LogEntry) -> None:
        self.log_view.append(entry)
        if entry.kind == "tx":
            self._sent += len(entry.raw)
        elif entry.kind in RX_KINDS:
            self._received += len(entry.raw)
        if entry.kind == "echo" and not self._echo_warned:
            self._echo_warned = True
            self.statusBar().showMessage("检测到转换器回显（发送的字节被转换器回传），已自动忽略", 10000)
        self._update_status()

    def _on_finished(self, result: object) -> None:
        if isinstance(result, CheckSummary):
            self._set_banner(result.message, BANNER_STYLES[result.verdict])
            return
        text = str(result)
        self.statusBar().showMessage(text, 5000)
        if text.startswith(ERROR_PREFIXES):
            self._set_banner(text, ERROR)

    # --- 辅助 ---
    def _set_banner(self, text: str, colors: tuple[str, str]) -> None:
        background, foreground = colors
        self.banner.setText(text)
        self.banner.setStyleSheet(
            f"background: {background}; color: {foreground}; padding: 8px; "
            "font-size: 14px; font-weight: bold; border-radius: 4px;")

    def _update_enabled(self) -> None:
        idle = not self._busy
        ready = self.port_open and idle
        for widget in (self.auto_address_button, self.check_button, self.scan_button,
                       self.read_button, self.di_edit, self.di_combo):
            widget.setEnabled(ready)
        for widget in (self.port_combo, self.refresh_button, self.open_button, self.baud_combo,
                       self.timeout_spin, self.retries_spin, self.address_edit):
            widget.setEnabled(idle)
        self.port_combo.setEnabled(idle and not self.port_open)
        self.refresh_button.setEnabled(idle and not self.port_open)
        self.stop_button.setEnabled(self._busy)

    def _update_status(self) -> None:
        self.status_label.setText(
            f"已发送 {self._sent} 字节 | 已接收 {self._received} 字节 | {self._port_desc}")

    def _load_settings(self) -> None:
        s = self.settings
        saved = str(s.value("port", ""))
        index = self.port_combo.findData(saved)
        # 不恢复模拟电表：避免上次演示后，现场接真表时仍停在模拟电表上
        if index >= 0 and not saved.startswith(SIM_PREFIX):
            self.port_combo.setCurrentIndex(index)
        self.baud_combo.setCurrentText(str(s.value("baud", "2400")))
        self.timeout_spin.setValue(int(s.value("timeout_ms", 1000)))
        self.retries_spin.setValue(int(s.value("retries", 1)))
        self.address_edit.setText(str(s.value("address", "")))

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("port", self.port_combo.currentData() or "")
        s.setValue("baud", self.baud_combo.currentText())
        s.setValue("timeout_ms", self.timeout_spin.value())
        s.setValue("retries", self.retries_spin.value())
        s.setValue("address", self.address_edit.text())
        s.sync()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        self._save_settings()
        self.worker.request_shutdown()  # 直接调用：中止正在进行的等待，并跳过已排队的操作
        if self.thread.isRunning():
            QMetaObject.invokeMethod(self.worker, "close_port",
                                     Qt.ConnectionType.BlockingQueuedConnection)
            self.thread.quit()
            self.thread.wait(5000)
        super().closeEvent(event)
