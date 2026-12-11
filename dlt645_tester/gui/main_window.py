"""主窗口（设计 §5.8）。串口 I/O 全部在 Worker 线程中，界面只经信号与之交互。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QMetaObject, QSettings, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QRegularExpressionValidator
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QSpinBox,
    QSplitter,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from ..checks import CheckSummary, Verdict, initial_rows
from ..export import write_csv
from ..edgelink import has_unconfirmed, write_edgelink_xls
from ..profile_run import ProfileReport
from ..protocol.profile import Profile, load_profiles
from ..protocol.catalog import CHECK_ITEMS, MANUAL_ITEMS, format_di
from ..protocol.frame import normalize_address
from ..protocol.modbus.decode import DTYPES, ORDERS
from ..protocol.modbus.frame import FUNC_NAMES, MAX_READ_COUNT
from ..session import LogEntry
from ..transport.base import FORMATS
from ..transport.serial_transport import list_ports
from ..transport.sim_transport import SimScenario
from .data_view import DataView
from .explore_dialog import ExploreDialog
from .log_view import LogView
from .worker import MODBUS_SIM_ID, RAW_DTYPE, SIM_PREFIX, Worker

__all__ = ["MainWindow"]

TITLE = "电表现场调试工具（DL/T 645 / Modbus RTU）"
PROTO_645 = "645"
PROTO_MODBUS = "modbus"
XLS_FILTER = "EdgeLink 点表 (*.xls)"
CSV_FILTER = "CSV 文件 (*.csv)"
PROTOCOLS = ((PROTO_645, "DL/T 645"), (PROTO_MODBUS, "Modbus RTU"))
PROTOCOL_DEFAULTS = {PROTO_645: ("2400", "8E1"), PROTO_MODBUS: ("9600", "8N1")}   # 切换协议时的缺省串口参数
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
ERROR_PREFIXES = ("表号格式错误", "数据标识格式错误", "程序内部错误", "Modbus 参数错误", "读表号失败")
BUILTIN_PROFILES = Path(__file__).resolve().parent.parent / "profiles"


class MainWindow(QMainWindow):
    request_open = Signal(str, int, float, int, str)
    request_close = Signal()
    request_settings = Signal(float, int)
    request_baud = Signal(int)
    request_check = Signal(str)
    request_read_address = Signal()
    request_read_di = Signal(str, str)
    request_scan = Signal(str)
    request_format = Signal(str)
    request_read_modbus = Signal(object)
    request_scan_slaves = Signal(object)
    request_scan_comm = Signal(object)
    request_explore = Signal(object)
    request_profile = Signal(object, str)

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
        self._loading = False
        self._report: ProfileReport | None = None
        self._last_device = ""
        self.user_profiles_dir = Path(logs_dir).parent / "profiles"   # 现场新增模板放这里（exe 同级）
        self.profiles: list[Profile] = []
        self.profile_errors: list[str] = []

        self.setWindowTitle(TITLE)
        self.resize(1280, 800)
        self._build_ui()

        self.worker = Worker(logs_dir, sim_delay)
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self._connect()
        self.thread.start()

        self.explore_dialog = ExploreDialog(self)
        self.explore_dialog.request_start.connect(self._on_explore_start)
        self.worker.explore_chunk.connect(self.explore_dialog.add_chunk)
        self._load_profiles()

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
        self.protocol_combo = QComboBox()
        for key, text in PROTOCOLS:
            self.protocol_combo.addItem(text, key)
        self.format_combo = QComboBox()
        self.format_combo.addItems([str(f) for f in FORMATS])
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
        for widget in (QLabel("协议"), self.protocol_combo, QLabel("串口"), self.port_combo,
                       self.refresh_button, QLabel("波特率"), self.baud_combo, QLabel("格式"),
                       self.format_combo, QLabel("超时"), self.timeout_spin,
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

        row645 = QHBoxLayout()
        row645.setContentsMargins(0, 0, 0, 0)
        for widget in (QLabel("表号"), self.address_edit, self.auto_address_button, self.check_button,
                       self.scan_button):
            row645.addWidget(widget)
        row645.addStretch(1)
        page645 = QWidget()
        page645.setLayout(row645)

        self.mb_slave_spin = QSpinBox()
        self.mb_slave_spin.setRange(1, 247)
        self.mb_func_combo = QComboBox()
        for func, text in FUNC_NAMES.items():
            self.mb_func_combo.addItem(f"{func:02X} {text}", func)
        self.mb_address_edit = QLineEdit("0")
        self.mb_address_edit.setToolTip("0 基协议地址：十进制或 0x 开头十六进制。说明书写 40001 的，这里填 0")
        self.mb_address_edit.setMaximumWidth(80)
        self.mb_type_combo = QComboBox()
        self.mb_type_combo.addItem("原始寄存器", RAW_DTYPE)
        for dtype, (_, _, text) in DTYPES.items():
            self.mb_type_combo.addItem(f"{dtype} {text}", dtype)
        self.mb_count_spin = QSpinBox()
        self.mb_count_spin.setRange(1, MAX_READ_COUNT)
        self.mb_count_spin.setValue(10)
        self.mb_order_combo = QComboBox()
        self.mb_order_combo.addItems(ORDERS)
        self.mb_order_combo.setToolTip("32 位值的字节排列：ABCD 标准大端；CDAB 字交换（很多电表用）")
        self.mb_scale_edit = QLineEdit("1")
        self.mb_scale_edit.setMaximumWidth(60)
        self.mb_read_button = QPushButton("读取")

        row_mb = QHBoxLayout()
        row_mb.setContentsMargins(0, 0, 0, 0)
        for widget in (QLabel("站号"), self.mb_slave_spin, self.mb_func_combo, QLabel("地址(0基)"),
                       self.mb_address_edit, QLabel("类型"), self.mb_type_combo, QLabel("数量"),
                       self.mb_count_spin, QLabel("字序"), self.mb_order_combo, QLabel("倍率"),
                       self.mb_scale_edit, self.mb_read_button):
            row_mb.addWidget(widget)
        row_mb.addStretch(1)

        self.scan_first_spin = QSpinBox()
        self.scan_first_spin.setRange(1, 247)
        self.scan_last_spin = QSpinBox()
        self.scan_last_spin.setRange(1, 247)
        self.scan_last_spin.setValue(247)
        self.scan_slaves_button = QPushButton("扫站号")
        self.scan_slaves_button.setToolTip("用当前波特率/格式，以上面的功能码和地址读 1 个寄存器，逐个探测站号；"
                                           "收到正常或异常应答都算发现设备")
        self.scan_comm_button = QPushButton("扫通讯参数")
        self.scan_comm_button.setToolTip("已知站号，依次试 6 种波特率 × 4 种格式，找到即切换")
        self.explore_button = QPushButton("寄存器探查…")
        row_mb2 = QHBoxLayout()
        row_mb2.setContentsMargins(0, 0, 0, 0)
        for widget in (QLabel("扫描站号"), self.scan_first_spin, QLabel("到"), self.scan_last_spin,
                       self.scan_slaves_button, self.scan_comm_button, self.explore_button):
            row_mb2.addWidget(widget)
        row_mb2.addStretch(1)
        page_mb = QWidget()
        mb_layout = QVBoxLayout(page_mb)
        mb_layout.setContentsMargins(0, 0, 0, 0)
        mb_layout.addLayout(row_mb)
        mb_layout.addLayout(row_mb2)

        self.proto_stack = QStackedWidget()
        self.proto_stack.addWidget(page645)
        self.proto_stack.addWidget(page_mb)
        self.proto_stack.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

        row2 = QHBoxLayout()
        row2.addWidget(self.proto_stack, 1)
        row2.addWidget(self.stop_button)

        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(300)
        self.profile_button = QPushButton("按模板读取")
        self.profile_button.setToolTip("读 CT/PT 变比和模板里全部 ECOWatch 点，给出建议倍率并做合理性校验")
        self.export_button = QPushButton("导出点表…")
        self.profile_dir_button = QPushButton("模板文件夹")
        self.profile_dir_button.setToolTip("打开程序旁的 profiles 文件夹：放入新的 *.json 模板后重启程序即可使用")
        row3 = QHBoxLayout()
        for widget in (QLabel("表型模板"), self.profile_combo, self.profile_button, self.export_button,
                       self.profile_dir_button):
            row3.addWidget(widget)
        row3.addStretch(1)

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
        manual.setContentsMargins(0, 0, 0, 0)
        for widget in (QLabel("手动读取 DI"), self.di_edit, self.di_combo, self.read_button):
            manual.addWidget(widget)
        manual.addStretch(1)
        self.manual_row = QWidget()
        self.manual_row.setLayout(manual)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.data_view)
        left_layout.addWidget(self.manual_row)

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
        layout.addLayout(row3)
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
        self.request_format.connect(w.set_format)
        self.request_read_modbus.connect(w.read_modbus)
        self.request_scan_slaves.connect(w.scan_slaves)
        self.request_scan_comm.connect(w.scan_comm)
        self.request_explore.connect(w.explore)
        self.request_profile.connect(w.run_profile)
        w.format_changed.connect(self._on_format_changed)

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
        self.address_edit.textChanged.connect(self._clear_report)
        self.mb_slave_spin.valueChanged.connect(self._clear_report)
        self.auto_address_button.clicked.connect(self.request_read_address.emit)
        self.check_button.clicked.connect(self._on_check)
        # 必须在界面线程直接调用：若直接连到 worker.stop，会排队到正忙的工作线程，检查结束后才执行
        self.stop_button.clicked.connect(self._on_stop)
        self.scan_button.clicked.connect(lambda: self.request_scan.emit(self.address_edit.text()))
        self.read_button.clicked.connect(
            lambda: self.request_read_di.emit(self.address_edit.text(), self.di_edit.text()))
        self.di_combo.activated.connect(self._on_di_chosen)
        self.baud_combo.currentTextChanged.connect(self._on_baud_selected)
        self.format_combo.currentTextChanged.connect(self._on_format_selected)
        self.protocol_combo.currentIndexChanged.connect(self._on_protocol_changed)
        self.mb_type_combo.currentIndexChanged.connect(lambda _i: self._update_enabled())
        self.mb_read_button.clicked.connect(self._on_read_modbus)
        self.scan_slaves_button.clicked.connect(self._on_scan_slaves)
        self.scan_comm_button.clicked.connect(self._on_scan_comm)
        self.explore_button.clicked.connect(self._on_explore)
        self.profile_button.clicked.connect(self._on_run_profile)
        self.profile_combo.activated.connect(self._on_profile_chosen)
        self.profile_combo.currentIndexChanged.connect(self._clear_report)
        self.export_button.clicked.connect(self._on_export)
        self.profile_dir_button.clicked.connect(self._open_profile_dir)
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
        self.port_combo.addItem("模拟电表（演示）- Modbus RTU 站号1 9600 8N1", MODBUS_SIM_ID)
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
                               self.timeout_spin.value() / 1000, self.retries_spin.value(),
                               self.format_combo.currentText())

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

    def _on_format_selected(self, text: str) -> None:
        if self.port_open and text:
            self.request_format.emit(text)

    def protocol(self) -> str:
        return self.protocol_combo.currentData()

    def _on_protocol_changed(self, _index: int = 0) -> None:
        """切换协议：换操作区、清结果表，并把波特率/格式改为该协议的常用缺省（仍可手动改）。"""
        self._clear_report()
        is_mb = self.protocol() == PROTO_MODBUS
        self._fill_profile_combo()
        self.proto_stack.setCurrentIndex(1 if is_mb else 0)
        self.manual_row.setVisible(not is_mb)
        self.data_view.reset_rows([] if is_mb else initial_rows())
        if not self._loading:
            baud, fmt = PROTOCOL_DEFAULTS[self.protocol()]
            self.baud_combo.setCurrentText(baud)
            self.format_combo.setCurrentText(fmt)
        if is_mb:
            self._set_banner("Modbus RTU：填站号、地址、类型后点「读取」。地址为 0 基协议地址"
                             "（说明书写 40001 的填 0）", NEUTRAL)
        else:
            self._set_banner("DL/T 645：输入表号后点「一键检查」（单表可留空，自动读表号）", NEUTRAL)
        self._update_enabled()

    def _on_read_modbus(self) -> None:
        self.request_read_modbus.emit({
            "slave": self.mb_slave_spin.value(),
            "func": self.mb_func_combo.currentData(),
            "address": self.mb_address_edit.text(),
            "dtype": self.mb_type_combo.currentData(),
            "count": self.mb_count_spin.value(),
            "order": self.mb_order_combo.currentText(),
            "scale": self.mb_scale_edit.text(),
        })

    # --- 扫描 / 探查 ---
    def _mb_target(self) -> dict:
        return {"slave": self.mb_slave_spin.value(), "func": self.mb_func_combo.currentData(),
                "address": self.mb_address_edit.text()}

    def _on_scan_slaves(self) -> None:
        self.request_scan_slaves.emit({**self._mb_target(), "first": self.scan_first_spin.value(),
                                       "last": self.scan_last_spin.value()})

    def _on_scan_comm(self) -> None:
        self.request_scan_comm.emit(self._mb_target())

    def _on_explore(self) -> None:
        self.explore_dialog.set_target(self.mb_slave_spin.value(), self.mb_func_combo.currentData())
        self.explore_dialog.set_ready(self.port_open and not self._busy)
        self.explore_dialog.show()
        self.explore_dialog.raise_()

    def _on_explore_start(self, params: dict) -> None:
        self.request_explore.emit(params)

    def _on_format_changed(self, text: str) -> None:
        self.format_combo.blockSignals(True)
        self.format_combo.setCurrentText(text)
        self.format_combo.blockSignals(False)

    # --- 表型模板 ---
    def _load_profiles(self) -> None:
        self.profiles, self.profile_errors = load_profiles(BUILTIN_PROFILES, self.user_profiles_dir)
        self._fill_profile_combo()
        if self.profile_errors:
            self.log_view.append(LogEntry(datetime.now(), "error",
                                          "✕ 模板加载失败：" + "；".join(self.profile_errors)))

    def _fill_profile_combo(self) -> None:
        current = self.profile_combo.currentData()
        self.profile_combo.clear()
        for prof in self.profiles:
            if prof.protocol == self.protocol():
                mark = "" if prof.verified else "（未核对）"
                self.profile_combo.addItem(f"{prof.name}{mark}", prof.key)
        index = self.profile_combo.findData(current)
        if index >= 0:
            self.profile_combo.setCurrentIndex(index)

    def _selected_profile(self) -> Profile | None:
        key = self.profile_combo.currentData()
        return next((p for p in self.profiles if p.key == key), None)

    def _on_profile_chosen(self, _index: int) -> None:
        """选模板时（串口未打开）把波特率/格式改为模板的缺省值。"""
        prof = self._selected_profile()
        if prof is not None and not self.port_open:
            self.baud_combo.setCurrentText(str(prof.baud))
            self.format_combo.setCurrentText(prof.format)
        if prof is not None and prof.note:
            self.statusBar().showMessage(prof.note, 15000)

    def _on_run_profile(self) -> None:
        prof = self._selected_profile()
        if prof is None:
            self._set_banner("当前协议没有可用的表型模板", ERROR)
            return
        if prof.protocol == PROTO_645:
            target = self.address_edit.text()
            if target.strip():
                try:
                    normalize_address(target)
                except ValueError as exc:
                    self._set_banner(f"表号格式错误：{exc}", ERROR)
                    return
        else:
            target = str(self.mb_slave_spin.value())
        self._clear_report()
        self.data_view.reset_rows([])
        self._set_banner(f"按模板「{prof.name}」读取中…", NEUTRAL)
        self.request_profile.emit(prof, target)

    def _clear_report(self) -> None:
        self._report = None
        self.export_button.setEnabled(False)

    def _on_export(self) -> None:
        if self._report is None:
            return
        rep = self._report
        stem = f"点表_{rep.profile.key}_{rep.target}_{datetime.now():%Y%m%d-%H%M%S}"
        default = self.user_profiles_dir.parent / f"{stem}.xls"
        path, chosen = QFileDialog.getSaveFileName(
            self, "导出点表", str(default), f"{XLS_FILTER};;{CSV_FILTER}")
        if not path:
            return
        as_csv = path.lower().endswith(".csv") or (chosen == CSV_FILTER and not path.lower().endswith(".xls"))
        warns: list[str] = []
        try:
            if as_csv:
                write_csv(rep, Path(path))
            else:
                device, ok = QInputDialog.getText(
                    self, "EdgeLink 设备名", "设备名（须与 EdgeLink 工程里的设备名一致，全平台唯一）：",
                    text=self._last_device or f"电表{rep.target[-4:]}")
                device = device.strip()
                if not ok or not device:
                    return
                self._last_device = device
                secondary = False
                if has_unconfirmed(rep):
                    answer = QMessageBox.question(
                        self, "一次值还是二次值？",
                        f"模板没有确认电压/电流/功率/电能是一次值还是二次值，本次读到 CT={rep.ct_text} PT={rep.pt_text}。\n\n"
                        "已对照液晶屏确认读数是二次值（需要乘变比）吗？\n"
                        "· 是：倍率乘上 CT/PT 导出\n· 否：倍率按 1 导出，导入后再手工改",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No)
                    secondary = answer == QMessageBox.StandardButton.Yes
                warns = write_edgelink_xls(rep, device, Path(path), assume_secondary=secondary)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "导出失败", f"无法写入 {path}：{exc}")
            return
        self.statusBar().showMessage(f"已导出 {path}", 10000)
        if warns:
            QMessageBox.information(self, "导入 EdgeLink 前请处理", "\n".join(warns))

    def _open_profile_dir(self) -> None:
        self.user_profiles_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.user_profiles_dir)))

    def _emit_settings(self) -> None:
        self.request_settings.emit(self.timeout_spin.value() / 1000, self.retries_spin.value())

    def _on_baud_changed(self, baud: int) -> None:
        self.baud_combo.blockSignals(True)
        self.baud_combo.setCurrentText(str(baud))
        self.baud_combo.blockSignals(False)

    def _on_port_state(self, opened: bool, message: str) -> None:
        newly_opened = opened and not self.port_open
        if newly_opened or not opened:
            self._clear_report()
        self.port_open = opened
        self.open_button.setText("关闭串口" if opened else "打开串口")
        if opened:
            self.state_label.setText("● 已打开")
            self.state_label.setStyleSheet("color: #2E7D32;")
            if newly_opened:
                # 新打开（而非仅改波特率）：清掉上一块表的结论、结果和字节计数，避免误读
                self._sent = self._received = 0
                self._echo_warned = False
                if self.protocol() == PROTO_MODBUS:
                    self.data_view.reset_rows([])
                    self._set_banner(f"已打开 {message}：填站号、地址、类型后点「读取」", NEUTRAL)
                else:
                    self.data_view.reset_rows(initial_rows())
                    self._set_banner(f"已打开 {message}：输入表号后点「一键检查」（单表可留空，自动读表号）",
                                     NEUTRAL)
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
        if isinstance(result, ProfileReport):
            self._report = result
            warns = [f.text for f in result.evaluation.findings if f.level == "warn"]
            ok = sum(1 for t in result.results if t.outcome.name == "OK")
            head = f"模板读取完成：成功 {ok}/{len(result.results)} 点，CT={result.ct_text} PT={result.pt_text}"
            if warns:
                self._set_banner(head + "。注意：" + "；".join(warns), BANNER_STYLES[Verdict.BAD_COMM])
            else:
                self._set_banner(head + "。可点「导出点表」", BANNER_STYLES[Verdict.OK_2007])
            self._update_enabled()
            return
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
                       self.read_button, self.di_edit, self.di_combo, self.mb_read_button,
                       self.scan_slaves_button, self.scan_comm_button):
            widget.setEnabled(ready)
        for widget in (self.port_combo, self.refresh_button, self.open_button, self.baud_combo,
                       self.format_combo, self.timeout_spin, self.retries_spin, self.address_edit,
                       self.mb_slave_spin, self.mb_func_combo, self.mb_address_edit, self.mb_type_combo,
                       self.mb_order_combo, self.mb_scale_edit):
            widget.setEnabled(idle)
        is_raw = self.mb_type_combo.currentData() == RAW_DTYPE
        self.mb_count_spin.setEnabled(idle and is_raw)
        self.mb_order_combo.setEnabled(idle and not is_raw)
        self.mb_scale_edit.setEnabled(idle and not is_raw)
        self.protocol_combo.setEnabled(idle and not self.port_open)
        self.profile_button.setEnabled(ready and self.profile_combo.count() > 0)
        self.profile_combo.setEnabled(idle)
        self.export_button.setEnabled(idle and self._report is not None)
        self.explore_dialog.set_ready(ready)
        self.port_combo.setEnabled(idle and not self.port_open)
        self.refresh_button.setEnabled(idle and not self.port_open)
        self.stop_button.setEnabled(self._busy)

    def _update_status(self) -> None:
        self.status_label.setText(
            f"已发送 {self._sent} 字节 | 已接收 {self._received} 字节 | {self._port_desc}")

    def _load_settings(self) -> None:
        s = self.settings
        self._loading = True   # 恢复保存的参数时，不要被「切换协议改缺省值」覆盖
        index = self.protocol_combo.findData(str(s.value("protocol", PROTO_645)))
        self.protocol_combo.setCurrentIndex(max(index, 0))
        self._on_protocol_changed()
        saved = str(s.value("port", ""))
        index = self.port_combo.findData(saved)
        # 不恢复模拟电表：避免上次演示后，现场接真表时仍停在模拟电表上
        if index >= 0 and not saved.startswith(SIM_PREFIX):
            self.port_combo.setCurrentIndex(index)
        self.baud_combo.setCurrentText(str(s.value("baud", "2400")))
        self.timeout_spin.setValue(int(s.value("timeout_ms", 1000)))
        self.retries_spin.setValue(int(s.value("retries", 1)))
        self.address_edit.setText(str(s.value("address", "")))
        self.format_combo.setCurrentText(str(s.value("format", PROTOCOL_DEFAULTS[self.protocol()][1])))
        self.mb_slave_spin.setValue(int(s.value("mb_slave", 1)))
        self.mb_func_combo.setCurrentIndex(max(self.mb_func_combo.findData(int(s.value("mb_func", 3))), 0))
        self.mb_address_edit.setText(str(s.value("mb_address", "0")))
        self.mb_type_combo.setCurrentIndex(max(self.mb_type_combo.findData(str(s.value("mb_type", RAW_DTYPE))), 0))
        self.mb_count_spin.setValue(int(s.value("mb_count", 10)))
        self.mb_order_combo.setCurrentText(str(s.value("mb_order", "ABCD")))
        self.mb_scale_edit.setText(str(s.value("mb_scale", "1")))
        self._loading = False

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("port", self.port_combo.currentData() or "")
        s.setValue("baud", self.baud_combo.currentText())
        s.setValue("timeout_ms", self.timeout_spin.value())
        s.setValue("retries", self.retries_spin.value())
        s.setValue("address", self.address_edit.text())
        s.setValue("protocol", self.protocol())
        s.setValue("format", self.format_combo.currentText())
        s.setValue("mb_slave", self.mb_slave_spin.value())
        s.setValue("mb_func", self.mb_func_combo.currentData())
        s.setValue("mb_address", self.mb_address_edit.text())
        s.setValue("mb_type", self.mb_type_combo.currentData())
        s.setValue("mb_count", self.mb_count_spin.value())
        s.setValue("mb_order", self.mb_order_combo.currentText())
        s.setValue("mb_scale", self.mb_scale_edit.text())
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
