"""数据项结果表：按分组显示数值、状态和说明。"""
from __future__ import annotations

from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QWidget

from ..checks import CheckRow, RowStatus

__all__ = ["DataView"]

STATUS_COLORS = {
    RowStatus.PASS: "#2E7D32",
    RowStatus.UNSUPPORTED: "#757575",
    RowStatus.FAIL: "#C62828",
    RowStatus.WARN: "#F9A825",
    RowStatus.SKIPPED: "#9E9E9E",
    RowStatus.INFO: "#1565C0",
    RowStatus.PROBE_YES: "#EF6C00",
    RowStatus.PROBE_NO: "#C62828",
    RowStatus.NOTICE: "#EF6C00",
    RowStatus.TIP: "#1565C0",
    RowStatus.FOUND: "#2E7D32",
}


class DataView(QTreeWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setColumnCount(4)
        self.setHeaderLabels(["数据项", "值", "状态", "说明"])
        self.setColumnWidth(0, 200)
        self.setColumnWidth(1, 170)
        self.setColumnWidth(2, 110)
        self.setRootIsDecorated(True)
        self._items: dict[str, QTreeWidgetItem] = {}
        self._groups: dict[str, QTreeWidgetItem] = {}

    def reset_rows(self, rows: list[CheckRow]) -> None:
        self.clear()
        self._items.clear()
        self._groups.clear()
        for row in rows:
            self.update_row(row)

    def _group(self, name: str) -> QTreeWidgetItem:
        group = self._groups.get(name)
        if group is None:
            group = QTreeWidgetItem(self, [name])
            font = QFont(group.font(0))
            font.setBold(True)
            group.setFont(0, font)
            group.setExpanded(True)
            self._groups[name] = group
        return group

    def update_row(self, row: CheckRow) -> None:
        item = self._items.get(row.key)
        if item is None:
            item = QTreeWidgetItem(self._group(row.group))
            self._items[row.key] = item
        item.setText(0, row.name)
        item.setText(1, row.value)
        item.setText(2, row.status.value)
        item.setText(3, row.detail)
        item.setForeground(2, QBrush(QColor(STATUS_COLORS[row.status])))
        for col in range(4):
            item.setToolTip(col, row.detail or row.status.value)
        self.scrollToItem(item)

    def value_of(self, key: str) -> str:
        return self._items[key].text(1)
