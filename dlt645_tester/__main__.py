"""启动入口：python -m dlt645_tester"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from .gui.main_window import MainWindow


def main() -> None:
    app = QApplication(sys.argv)
    window = MainWindow(logs_dir=Path(__file__).resolve().parent.parent / "logs")
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
