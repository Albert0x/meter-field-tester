"""寄存器探查窗口：按地址段批量读取，每个寄存器同时显示多种类型/字序的解读，帮助对照说明书找地址。"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..protocol.modbus.decode import EXPLORE_COLUMNS, interpret
from ..protocol.modbus.frame import MAX_READ_COUNT, register_ref

__all__ = ["ExploreDialog", "MAX_EXPLORE"]

MAX_EXPLORE = 2000   # 一次最多探查的寄存器个数（更多请分段，避免表格过大、读取过久）
HEADERS = ("地址", "习惯编号", "HEX") + EXPLORE_COLUMNS


class ExploreDialog(QDialog):
    request_start = Signal(object)   # params 交给 Worker.explore

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("寄存器探查（Modbus）")
        self.resize(1100, 640)
        self.func = 3
        self.slave = 1

        self.start_edit = QLineEdit("0")
        self.start_edit.setMaximumWidth(90)
        self.start_edit.setToolTip("0 基协议地址，十进制或 0x 开头十六进制")
        self.total_spin = QSpinBox()
        self.total_spin.setRange(1, MAX_EXPLORE)
        self.total_spin.setValue(100)
        self.chunk_spin = QSpinBox()
        self.chunk_spin.setRange(1, MAX_READ_COUNT)
        self.chunk_spin.setValue(50)
        self.chunk_spin.setToolTip("每次读取的寄存器个数。一块里只要有一个地址不存在，整块都会返回异常；"
                                   "遇到异常可把这个数调小，缩小范围定位")
        self.start_button = QPushButton("开始读取")
        self.target_label = QLabel()

        bar = QHBoxLayout()
        for w in (self.target_label, QLabel("起始地址"), self.start_edit, QLabel("个数"), self.total_spin,
                  QLabel("每次读取"), self.chunk_spin, self.start_button):
            bar.addWidget(w)
        bar.addStretch(1)

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.hint = QLabel("提示：先在液晶屏上读一个已知值（如 A 相电压 220.x V），在表里找到哪一列、哪一行"
                           "出现这个数，就能确定地址、类型和字序。32 位列 = 本行与下一行两个寄存器拼成。")
        self.hint.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.hint)
        self.start_button.clicked.connect(self._on_start)

    def set_target(self, slave: int, func: int) -> None:
        self.slave, self.func = slave, func
        self.target_label.setText(f"站号 {slave}  功能码 {func:02X}H")

    def set_ready(self, ready: bool) -> None:
        self.start_button.setEnabled(ready)

    def _on_start(self) -> None:
        self.table.setRowCount(0)
        self.request_start.emit({"slave": self.slave, "func": self.func, "start": self.start_edit.text(),
                                 "total": self.total_spin.value(), "chunk": self.chunk_spin.value()})

    def add_chunk(self, start: int, registers: bytes | None, error: str) -> None:
        if registers is None:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(str(start)))
            self.table.setItem(row, 1, QTableWidgetItem(register_ref(self.func, start)))
            item = QTableWidgetItem(f"✕ {error}")
            item.setForeground(QBrush(QColor("#C62828")))
            self.table.setItem(row, 2, item)
            self.table.setSpan(row, 2, 1, len(HEADERS) - 2)
            return
        for i, cells in enumerate(interpret(registers)):
            row = self.table.rowCount()
            self.table.insertRow(row)
            addr = start + i
            word = registers[2 * i:2 * i + 2].hex().upper()
            for col, text in enumerate((str(addr), register_ref(self.func, addr), word) + cells):
                self.table.setItem(row, col, QTableWidgetItem(text))
