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


# --- Modbus RTU ---
def _modbus_window(tmp_path):
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    w.show()
    w.protocol_combo.setCurrentIndex(w.protocol_combo.findData("modbus"))
    return w


def test_protocol_switch_sets_serial_defaults(qapp, tmp_path):
    w = _modbus_window(tmp_path)
    assert w.baud_combo.currentText() == "9600" and w.format_combo.currentText() == "8N1"
    assert not w.manual_row.isVisible() and w.proto_stack.currentIndex() == 1
    w.protocol_combo.setCurrentIndex(w.protocol_combo.findData("645"))
    assert w.baud_combo.currentText() == "2400" and w.format_combo.currentText() == "8E1"
    w.close()


def test_modbus_read_with_simulator(qapp, tmp_path):
    w = _modbus_window(tmp_path)
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:MODBUS"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    assert not w.protocol_combo.isEnabled()
    w.mb_type_combo.setCurrentIndex(w.mb_type_combo.findData("f32"))
    w.mb_address_edit.setText("0")
    w.mb_read_button.click()
    assert wait_until(lambda: "220.1" in w.statusBar().currentMessage())
    assert w.data_view.value_of("mb:1:3:0:f32:ABCD:1") == "220.1"
    assert "CRC 校验" in w.log_view.text() and "40001" in w.log_view.text()

    w.mb_type_combo.setCurrentIndex(w.mb_type_combo.findData("raw"))
    w.mb_address_edit.setText("0x100")
    w.mb_count_spin.setValue(2)
    assert wait_until(lambda: w.mb_read_button.isEnabled())
    w.mb_read_button.click()
    assert wait_until(lambda: "mb:1:3:256:raw2" in w.data_view._items)
    assert w.data_view.value_of("mb:1:3:256:raw2") == "[256]=0001H(1) [257]=0050H(80)"
    w.close()


def test_modbus_wrong_format_no_reply_and_bad_address(qapp, tmp_path):
    w = _modbus_window(tmp_path)
    w.timeout_spin.setValue(100)
    w.retries_spin.setValue(0)
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:MODBUS"))
    w.format_combo.setCurrentText("8E1")
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    key = "mb:1:3:0:raw10"

    def status():
        item = w.data_view._items.get(key)
        return item.text(2) if item else ""

    w.mb_read_button.click()
    assert wait_until(lambda: status() == "✕" and w.mb_read_button.isEnabled())
    assert "未收到任何回应" in w.data_view._items[key].text(3)
    w.format_combo.setCurrentText("8N1")   # 打开状态下改格式，立即生效
    assert wait_until(lambda: w._port_desc.endswith("9600 8N1") and w.mb_read_button.isEnabled())
    w.mb_read_button.click()
    assert wait_until(lambda: status() == "✓" and w.mb_read_button.isEnabled())
    w.mb_address_edit.setText("abc")
    w.mb_read_button.click()
    assert wait_until(lambda: w.banner.text().startswith("Modbus 参数错误"))
    w.close()


def test_protocol_and_modbus_fields_persist(qapp, tmp_path):
    w = _modbus_window(tmp_path)
    w.mb_slave_spin.setValue(17)
    w.format_combo.setCurrentText("8N2")
    w.close()
    w2 = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    assert w2.protocol() == "modbus" and w2.mb_slave_spin.value() == 17
    assert w2.format_combo.currentText() == "8N2" and w2.baud_combo.currentText() == "9600"
    w2.close()


# --- 扫描 / 探查 / 模板 / 导出 ---
def _open_modbus_sim(tmp_path, baud="9600", fmt="8N1"):
    w = _modbus_window(tmp_path)
    w.timeout_spin.setValue(200)
    w.retries_spin.setValue(0)
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:MODBUS"))
    w.baud_combo.setCurrentText(baud)
    w.format_combo.setCurrentText(fmt)
    w.open_button.click()
    assert wait_until(lambda: w.port_open and w.mb_read_button.isEnabled())
    return w


def test_scan_slaves_in_gui(qapp, tmp_path):
    w = _open_modbus_sim(tmp_path)
    w.scan_first_spin.setValue(1)
    w.scan_last_spin.setValue(3)
    w.scan_slaves_button.click()
    assert wait_until(lambda: "扫描完成" in w.statusBar().currentMessage())
    assert w.data_view.value_of("scan:1") == "9600 8N1"
    w.close()


def test_scan_comm_syncs_combos(qapp, tmp_path):
    w = _open_modbus_sim(tmp_path, baud="4800", fmt="8E1")
    w.scan_comm_button.click()
    assert wait_until(lambda: "已切换" in w.statusBar().currentMessage(), 30000)
    assert w.baud_combo.currentText() == "9600" and w.format_combo.currentText() == "8N1"
    assert w._port_desc.endswith("9600 8N1")
    w.close()


def test_explore_dialog_fills_table(qapp, tmp_path):
    w = _open_modbus_sim(tmp_path)
    w.explore_button.click()
    d = w.explore_dialog
    assert d.isVisible() and d.start_button.isEnabled()
    d.total_spin.setValue(30)
    d.chunk_spin.setValue(20)
    d.start_button.click()
    assert wait_until(lambda: "寄存器探查完成" in w.statusBar().currentMessage())
    assert d.table.item(0, 5).text() == "220.1"          # f32 ABCD 列
    assert d.table.rowCount() == 21 and d.table.item(20, 2).text().startswith("✕")   # 20–29 越界 → 异常
    w.close()


def test_profile_run_and_export_modbus(qapp, tmp_path, monkeypatch):
    w = _open_modbus_sim(tmp_path)
    w.profile_combo.setCurrentIndex(w.profile_combo.findData("demo_modbus_sim"))
    assert not w.export_button.isEnabled()
    w.profile_button.click()
    assert wait_until(lambda: w.banner.text().startswith("模板读取完成") and w.export_button.isEnabled())
    assert "CT=80" in w.banner.text()
    assert "建议倍率 80" in w.data_view._items["tag:Ia"].text(3)
    out = tmp_path / "out.csv"
    monkeypatch.setattr("dlt645_tester.gui.main_window.QFileDialog.getSaveFileName",
                        lambda *a, **k: (str(out), ""))
    w.export_button.click()
    text = out.read_text(encoding="utf-8-sig")
    assert "点名,名称,协议" in text and "Ia,A相电流,Modbus RTU,1,03H,6,40007" in text
    xls = tmp_path / "out.xls"
    monkeypatch.setattr("dlt645_tester.gui.main_window.QFileDialog.getSaveFileName",
                        lambda *a, **k: (str(xls), "EdgeLink 点表 (*.xls)"))
    monkeypatch.setattr("dlt645_tester.gui.main_window.QInputDialog.getText", lambda *a, **k: ("演示表", True))
    monkeypatch.setattr("dlt645_tester.gui.main_window.QMessageBox.information", lambda *a, **k: None)
    w.export_button.click()
    data = xls.read_bytes()
    assert data[:4] == bytes.fromhex("D0CF11E0") and "演示表:IL1".encode("utf-16-le") in data
    w.open_button.click()
    assert wait_until(lambda: not w.port_open)
    assert not w.export_button.isEnabled()
    w.protocol_combo.setCurrentIndex(w.protocol_combo.findData("645"))
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:THREE_PHASE_2007"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    assert not w.export_button.isEnabled()
    w.close()


def test_profile_run_645_auto_address(qapp, tmp_path):
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    w.show()
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:THREE_PHASE_2007"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    w.address_edit.setText("")
    w.profile_combo.setCurrentIndex(w.profile_combo.findData("dlt645_generic_3p"))
    w.profile_button.click()
    assert wait_until(lambda: w.banner.text().startswith("模板读取完成"), 30000)
    assert w.address_edit.text() == "000012345678" and "液晶屏" in w.banner.text()
    assert w.data_view.value_of("ratio:ct") == "80"
    w.close()


def test_profile_combo_follows_protocol(qapp, tmp_path):
    w = _modbus_window(tmp_path)
    keys = {w.profile_combo.itemData(i) for i in range(w.profile_combo.count())}
    assert "demo_modbus_sim" in keys and "dlt645_generic_3p" not in keys
    w.protocol_combo.setCurrentIndex(w.protocol_combo.findData("645"))
    keys = {w.profile_combo.itemData(i) for i in range(w.profile_combo.count())}
    assert keys == {"dlt645_generic_3p"}
    w.close()
