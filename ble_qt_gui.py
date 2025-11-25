import sys
from typing import Dict
from pathlib import Path
from PyQt6 import uic
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QListWidgetItem,
    QMessageBox,
    QFileDialog,
)
from PyQt6.QtCore import Qt, QTimer

from ble_qt_manager import BleQtManager
from calibration_core import DosimeterData, main as run_dose_calibration 

class MainBleWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        uic.loadUi("main_window.ui", self)

 
        self.ble = BleQtManager()

        self.temp_rows: Dict[str, int] = {}

        self.ble.deviceFound.connect(self.on_device_found)
        self.ble.scanFinished.connect(self.on_scan_finished)
        self.ble.connected.connect(self.on_connected)
        self.ble.disconnected.connect(self.on_disconnected)
        self.ble.logMessage.connect(self.append_log_acq)
        self.ble.temperatureReceived.connect(self.on_temperature)

        # 4) Connect Acquisition tab buttons
        self.btnScan.clicked.connect(self.on_scan_clicked)
        self.btnConnect.clicked.connect(self.on_connect_clicked)
        self.btnDisconnect.clicked.connect(self.on_disconnect_clicked)
        self.btnStartCapture.clicked.connect(self.on_start_capture_clicked)
        self.btnStopCapture.clicked.connect(self.on_stop_capture_clicked)
        self.btnSaveCsv.clicked.connect(self.on_save_csv_clicked)

        self.btnLoadCsv.clicked.connect(self.on_load_csv_clicked)
        self.btnRemoveCsv.clicked.connect(self.on_remove_csv_clicked)
        self.btnRunCalibration.clicked.connect(self.on_run_calibration_clicked)
        self.btnSaveCalibration.clicked.connect(self.on_save_calibration_clicked)

        header = self.tableTemps.horizontalHeader()
        header.setStretchLastSection(True)


        self.temp_timer = QTimer(self)
        self.temp_timer.setInterval(10_000)  # 10 seconds
        self.temp_timer.timeout.connect(self.poll_temperatures)
        self.temp_timer.start()

        self.lblStatusAcq.setText("Status: Idle")

        # Optional: select Acquisition tab on startup
        self.tabWidget.setCurrentWidget(self.tabAcquisition)

    # ========================
    # Acquisition tab helpers
    # ========================

    def append_log_acq(self, text: str):
        """Append a line to the Acquisition log."""
        self.txtLogAcq.appendPlainText(text)
        # autoscroll
        bar = self.txtLogAcq.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.lblStatusAcq.setText(f"Status: {text}")

    def get_selected_address(self) -> str:
        """Return the BLE MAC of the selected device in listDevices, or ''."""
        item = self.listDevices.currentItem()
        if not item:
            return ""
        return item.data(Qt.ItemDataRole.UserRole)

    def ensure_temp_row(self, address: str):
        """Ensure there's a row in tableTemps for this address."""
        if address in self.temp_rows:
            return
        row = self.tableTemps.rowCount()
        self.tableTemps.insertRow(row)
        self.temp_rows[address] = row

        addr_item = self.tableTemps.item(row, 0)
        if addr_item is None:
            addr_item = self._make_readonly_item(address)
            self.tableTemps.setItem(row, 0, addr_item)
        else:
            addr_item.setText(address)

        # Ambient and MCU placeholders
        if self.tableTemps.item(row, 1) is None:
            self.tableTemps.setItem(row, 1, self._make_readonly_item("NaN"))
        if self.tableTemps.item(row, 2) is None:
            self.tableTemps.setItem(row, 2, self._make_readonly_item("NaN"))

    @staticmethod
    def _make_readonly_item(text: str):
        from PyQt6.QtWidgets import QTableWidgetItem
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        return item

    # ========================
    # BLE signal handlers
    # ========================

    def on_device_found(self, address: str, name: str):
        """Called by BleQtManager when a CB100 device is discovered."""
        display = f"{name} [{address}]"
        # Update if already exists
        for i in range(self.listDevices.count()):
            existing = self.listDevices.item(i)
            if existing.data(Qt.ItemDataRole.UserRole) == address:
                existing.setText(display)
                return

        # Otherwise add new
        item = QListWidgetItem(display)
        item.setData(Qt.ItemDataRole.UserRole, address)
        self.listDevices.addItem(item)

    def on_scan_finished(self):
        self.append_log_acq("Scan finished")

    def on_connected(self, address: str):
        name = self.ble.get_device_name(address)
        self.append_log_acq(f"Connected to {name} [{address}]")
        self.ensure_temp_row(address)

    def on_disconnected(self, address: str):
        name = self.ble.get_device_name(address)
        self.append_log_acq(f"Disconnected from {name} [{address}]")

    def on_temperature(self, address: str, amb: float, mcu: float):
        """Update the temperature table when we receive a reading."""
        self.ensure_temp_row(address)
        row = self.temp_rows[address]

        if amb == amb:  # not NaN
            self.tableTemps.item(row, 1).setText(f"{amb:.2f}")
        if mcu == mcu:
            self.tableTemps.item(row, 2).setText(f"{mcu:.2f}")

    # ========================
    # Acquisition button slots
    # ========================

    def on_scan_clicked(self):
        """User clicked 'Scan'."""
        self.listDevices.clear()
        self.temp_rows.clear()
        self.tableTemps.setRowCount(0)
        self.append_log_acq("Starting scan...")
        self.ble.start_scan(timeout=5.0)

    def on_connect_clicked(self):
        """User clicked 'Connect'."""
        addr = self.get_selected_address()
        if not addr:
            QMessageBox.information(self, "Info", "Select a device first.")
            return
        self.append_log_acq(f"Connecting to {addr}...")
        self.ble.connect_device(addr)

    def on_disconnect_clicked(self):
        """User clicked 'Disconnect'."""
        addr = self.get_selected_address()
        if not addr:
            QMessageBox.information(self, "Info", "Select a device first.")
            return
        self.append_log_acq(f"Disconnecting from {addr}...")
        self.ble.disconnect_device(addr)

    def poll_temperatures(self):
        """Periodic timer: ask each connected device for ambient temperature."""
        for addr in self.ble.get_connected_addresses():
            self.ble.request_temperature(addr)

    def on_start_capture_clicked(self):
        """Start capturing sensor data for the selected device (placeholder)."""
        addr = self.get_selected_address()
        if not addr:
            QMessageBox.information(self, "Info", "Select a device first.")
            return
        self.append_log_acq(f"[TODO] Start capture for {addr}")

    def on_stop_capture_clicked(self):
        """Stop capturing sensor data (placeholder)."""
        addr = self.get_selected_address()
        if not addr:
            QMessageBox.information(self, "Info", "Select a device first.")
            return
        self.append_log_acq(f"[TODO] Stop capture for {addr}")

    def on_save_csv_clicked(self):
        """Save captured data for the selected device (placeholder)."""
        addr = self.get_selected_address()
        if not addr:
            QMessageBox.information(self, "Info", "Select a device first.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save CSV", f"{addr.replace(':', '')}.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        # TODO: use your BLE data buffer & write CSV here.
        self.append_log_acq(f"[TODO] Save CSV for {addr} -> {path}")

    # ========================
    # Calibration tab slots (stubs)
    # ========================

    def on_load_csv_clicked(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Load CSV", "", "CSV files (*.csv)"
        )
        if not path:
            return
        self.txtLogCal.appendPlainText(f"Loaded CSV: {path}")
        # TODO: populate tableDatasets and tablePairs

    def on_remove_csv_clicked(self):
        self.txtLogCal.appendPlainText("[TODO] Remove selected CSV")

    def on_run_calibration_clicked(self):
        self.txtLogCal.appendPlainText("[TODO] Run calibration using main_scale.py")

    def on_save_calibration_clicked(self):
        self.txtLogCal.appendPlainText("[TODO] Save calibration parameters")

    # ========================
    # Window close handling
    # ========================

    def closeEvent(self, event):
        """Ensure BLE thread is shut down when the window closes."""
        self.ble.disconnect_all()
        self.ble.shutdown()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    win = MainBleWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
