"""报文日志控件：原始十六进制 + 逐字段含义，按类型着色（设计 §5.9）。"""
from __future__ import annotations

from collections import deque

from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..logformat import format_entry
from ..session import LogEntry

__all__ = ["LogView"]

COLORS = {
    "tx": "#1565C0",
    "rx": "#2E7D32",
    "abnormal": "#EF6C00",
    "error": "#C62828",
    "echo": "#757575",
    "info": "#455A64",
}
MAX_ENTRIES = 20000


class LogView(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._entries: deque[LogEntry] = deque(maxlen=MAX_ENTRIES)

        self.detail_box = QCheckBox("详细")
        self.detail_box.setChecked(True)
        self.detail_box.setToolTip("勾选：逐字段显示每个字节的含义；不勾选：每帧只显示摘要和原始字节")
        self.clear_button = QPushButton("清空")
        self.save_button = QPushButton("保存")

        bar = QHBoxLayout()
        bar.addWidget(QLabel("报文日志"))
        bar.addStretch(1)
        bar.addWidget(self.detail_box)
        bar.addWidget(self.clear_button)
        bar.addWidget(self.save_button)

        self.edit = QPlainTextEdit()
        self.edit.setReadOnly(True)
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.edit.setMaximumBlockCount(100_000)
        font = QFont("Consolas", 10)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.edit.setFont(font)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.edit)

        self.detail_box.toggled.connect(self._rerender)
        self.clear_button.clicked.connect(self.clear)
        self.save_button.clicked.connect(self._save)

    def append(self, entry: LogEntry) -> None:
        self._entries.append(entry)
        self._render(entry)
        bar = self.edit.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear(self) -> None:
        self._entries.clear()
        self.edit.clear()

    def text(self) -> str:
        return self.edit.toPlainText()

    def _render(self, entry: LogEntry) -> None:
        lines = format_entry(entry, self.detail_box.isChecked())
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(COLORS.get(entry.kind, "#000000")))
        cursor = self.edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.edit.document().isEmpty():
            cursor.insertBlock()
        cursor.insertText("\n".join(lines), fmt)

    def _rerender(self) -> None:
        self.edit.clear()
        for entry in self._entries:
            self._render(entry)

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "保存日志", "dlt645-log.txt", "文本文件 (*.txt *.log)")
        if not path:
            return
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            for entry in self._entries:
                fh.write("\n".join(format_entry(entry, True)) + "\n")
