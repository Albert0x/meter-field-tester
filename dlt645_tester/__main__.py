"""启动入口：python -m dlt645_tester"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from .gui.main_window import MainWindow


def _logs_dir() -> Path:
    # 打包成 exe（PyInstaller）后 __file__ 位于临时解压目录、退出即删，日志改放 exe 同级目录
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "logs"
    return Path(__file__).resolve().parent.parent / "logs"


def main() -> None:
    app = QApplication(sys.argv)
    window = MainWindow(logs_dir=_logs_dir())
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
