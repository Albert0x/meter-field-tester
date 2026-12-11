from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from dlt645_tester.gui.main_window import MainWindow


def wait_until(cond, ms=15000):
    for _ in range(ms // 50):
        if cond():
            return True
        QTest.qWait(50)
    return False


def test_check_with_simulator(qapp, tmp_path):
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    w.show()
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:THREE_PHASE_2007"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    w.address_edit.setText("12345678")
    w.check_button.click()
    assert wait_until(lambda: w.banner.text().startswith("通信正常"))
    assert w.data_view.value_of("02010100") == "220.1 V"
    assert "前导唤醒字节" in w.log_view.text()
    w.close()


def test_reopen_resets_banner_rows_and_counters(qapp, tmp_path):
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    w.show()
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:THREE_PHASE_2007"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    w.address_edit.setText("000012345678")
    w.check_button.click()
    assert wait_until(lambda: w.banner.text().startswith("通信正常"))
    assert wait_until(lambda: w.open_button.isEnabled())
    w.open_button.click()
    assert wait_until(lambda: not w.port_open)
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    assert w.banner.text().startswith("已打开")
    assert w.data_view.value_of("02010100") == "—"
    assert w.status_label.text().startswith("已发送 0 字节 | 已接收 0 字节")
    w.close()


def test_stop_button_interrupts_running_check(qapp, tmp_path):
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    w.show()
    w.timeout_spin.setValue(300)
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:SILENT"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    w.address_edit.setText("000012345678")
    w.check_button.click()
    assert wait_until(lambda: w.stop_button.isEnabled())
    w.stop_button.click()
    assert wait_until(lambda: w.banner.text() != "检查中…")
    assert w.banner.text().startswith("已停止")
    w.close()


def _window(tmp_path):
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    w.show()
    return w


def test_invalid_address_shows_error_banner(qapp, tmp_path):
    w = _window(tmp_path)
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:THREE_PHASE_2007"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    w.address_edit.setText("1234567890123")
    w.check_button.click()
    assert w.banner.text().startswith("表号格式错误")
    w.close()


def test_close_during_check_is_fast(qapp, tmp_path):
    import time
    w = _window(tmp_path)
    w.timeout_spin.setValue(3000)
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:SILENT"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    w.address_edit.setText("000012345678")
    w.check_button.click()
    assert wait_until(lambda: w.stop_button.isEnabled())
    QTest.qWait(200)
    t0 = time.monotonic()
    w.close()
    assert time.monotonic() - t0 < 1.0


def _entry(i):
    from datetime import datetime
    from dlt645_tester.session import LogEntry
    return LogEntry(datetime.now(), "info", f"entry-{i:03d}")


def test_detail_toggle_rerenders_only_recent_entries(qapp):
    from dlt645_tester.gui.log_view import LogView
    view = LogView()
    view.RERENDER_LIMIT = 10
    for i in range(30):
        view.append(_entry(i))
    view.detail_box.setChecked(False)
    assert "entry-029" in view.text() and "entry-000" not in view.text()


def test_save_failure_shows_warning(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from dlt645_tester.gui.log_view import LogView
    warnings = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(tmp_path), "")))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a)))
    view = LogView()
    view.append(_entry(1))
    view.save_button.click()
    assert warnings


def _fake_ports(monkeypatch, ports):
    import dlt645_tester.gui.main_window as mw
    monkeypatch.setattr(mw, "list_ports", lambda: list(ports))


def test_startup_does_not_restore_simulator_port(qapp, tmp_path, monkeypatch):
    ports = [("COM3", "USB-SERIAL CH340 (COM3)")]
    _fake_ports(monkeypatch, ports)
    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    s.setValue("port", "SIM:THREE_PHASE_2007")
    w = MainWindow(tmp_path, s, sim_delay=0.0)
    assert w.port_combo.currentData() == "COM3"
    w.close()


def test_startup_restores_saved_real_port(qapp, tmp_path, monkeypatch):
    _fake_ports(monkeypatch, [("COM3", "COM3"), ("COM5", "COM5")])
    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    s.setValue("port", "COM5")
    w = MainWindow(tmp_path, s, sim_delay=0.0)
    assert w.port_combo.currentData() == "COM5"
    w.close()


def test_plugged_in_port_replaces_simulator_selection(qapp, tmp_path, monkeypatch):
    ports = []
    _fake_ports(monkeypatch, ports)
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    assert str(w.port_combo.currentData()).startswith("SIM:")
    ports.append(("COM3", "USB-SERIAL CH340 (COM3)"))
    w._poll_ports()
    assert w.port_combo.currentData() == "COM3"
    # 拔掉后回到第一项（模拟电表），不报错
    ports.clear()
    w._poll_ports()
    assert str(w.port_combo.currentData()).startswith("SIM:")
    w.close()


def test_new_port_keeps_existing_real_selection(qapp, tmp_path, monkeypatch):
    ports = [("COM3", "COM3")]
    _fake_ports(monkeypatch, ports)
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    assert w.port_combo.currentData() == "COM3"
    ports.append(("COM9", "COM9"))
    w._poll_ports()
    assert w.port_combo.currentData() == "COM3"
    w.close()


def test_poll_skipped_while_port_open(qapp, tmp_path, monkeypatch):
    ports = []
    _fake_ports(monkeypatch, ports)
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    w.show()
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:THREE_PHASE_2007"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    ports.append(("COM3", "COM3"))
    w._poll_ports()
    assert w.port_combo.currentData() == "SIM:THREE_PHASE_2007"
    w.close()
