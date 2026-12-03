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
