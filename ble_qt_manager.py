
import asyncio
import threading
import struct
from dataclasses import dataclass
from typing import Dict, Optional

from PyQt6.QtCore import QObject, pyqtSignal

from bleak import BleakScanner, BleakClient


CHAR_UUID = "0000fe42-0000-1000-8000-00805f9b34fb"

TELEMETRY_PREFIX_SENSOR_DATA = 0x01
TELEMETRY_PREFIX_DIAGNOSTIC = 0x02
TELEMETRY_PREFIX_RAM_INFO = 0x03
TELEMETRY_PREFIX_FLASH_INFO = 0x04
TELEMETRY_PREFIX_BATTERY_INFO = 0x05
TELEMETRY_PREFIX_TEMPERATURE = 0x06
TELEMETRY_PREFIX_SYSTEM_CONFIG = 0x07
TELEMETRY_PREFIX_FIRMWARE = 0x08
TELEMETRY_PREFIX_TEXT_RESPONSE = 0x09


@dataclass
class BleSession:
    address: str
    name: str
    client: BleakClient
    notify_char_uuid: Optional[str] = None
    write_char_uuid: Optional[str] = None


class BleQtManager(QObject):
    # Signals to the GUI
    deviceFound = pyqtSignal(str, str)          # address, name
    scanFinished = pyqtSignal()
    connected = pyqtSignal(str)                 # address
    disconnected = pyqtSignal(str)              # address
    logMessage = pyqtSignal(str)
    temperatureReceived = pyqtSignal(str, float, float)  # address, amb, mcu (NaN if missing)
    rawTelemetry = pyqtSignal(str, bytes)       # address, raw payload

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

        self._sessions: Dict[str, BleSession] = {}
        self._known_devices: Dict[str, str] = {}  # address -> name

        self.logMessage.emit("BLE manager initialised")

    # === Internal event loop handling ===

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _submit(self, coro):
        """Schedule a coroutine to run in the BLE event loop."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def shutdown(self):
        """Stop BLE event loop and thread."""
        try:
            if self._loop.is_running():
                self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread.is_alive():
                self._thread.join(timeout=2.0)
        except Exception as e:
            self.logMessage.emit(f"Error shutting down BLE loop: {e}")

    # === Public helpers for GUI ===

    def get_connected_addresses(self):
        return list(self._sessions.keys())

    def get_device_name(self, address: str) -> str:
        if address in self._sessions:
            return self._sessions[address].name
        return self._known_devices.get(address, address)

    # === Scanning ===

    def start_scan(self, timeout: float = 5.0):
        """Start scanning for CB100- devices."""
        self.logMessage.emit(f"Starting BLE scan for {timeout:.1f} s")
        self._submit(self._scan_async(timeout))

    async def _scan_async(self, timeout: float):
        try:
            devices = await BleakScanner.discover(timeout=timeout)
            self._known_devices.clear()
            for dev in devices:
                name = dev.name or ""
                # Filter to CB100 devices – adapt if needed
                if not name:
                    continue
                if not name.startswith("CB100-"):
                    continue
                self._known_devices[dev.address] = name
                self.deviceFound.emit(dev.address, name)
            self.logMessage.emit(f"Scan finished, found {len(self._known_devices)} CB100 devices")
        except Exception as e:
            self.logMessage.emit(f"Error during BLE scan: {e}")
        finally:
            self.scanFinished.emit()

    # === Connect / disconnect ===

    def connect_device(self, address: str):
        """Connect to a specific device (by MAC address)."""
        name = self._known_devices.get(address, address)
        self.logMessage.emit(f"Connecting to {name} [{address}]")
        self._submit(self._connect_async(address, name))

    async def _connect_async(self, address: str, name: str):
        if address in self._sessions:
            self.logMessage.emit(f"Already connected to {address}")
            self.connected.emit(address)
            return

        client = BleakClient(address, timeout=10.0)
        try:
            await client.connect()
            self.logMessage.emit(f"Connected (GATT) to {name} [{address}]")

            # ---- Service discovery, compatible with older Bleak ----
            services = None
            service_discovery_method = "unknown"

            # Try modern API only if it exists
            if hasattr(client, "get_services"):
                try:
                    services = await client.get_services()
                    service_discovery_method = "modern get_services()"
                except Exception as e:
                    self.logMessage.emit(
                        f"{name} [{address}] get_services() failed: {e}"
                    )
                    services = None

            # If that didn't work, try direct client.services
            if services is None:
                try:
                    services = client.services
                    service_discovery_method = "direct client.services"
                except Exception as e:
                    self.logMessage.emit(
                        f"{name} [{address}] no services available via client.services: {e}"
                    )
                    services = None

            notify_uuid = None
            write_uuid = None
            service_count = 0

            if services is not None:
                for service in services:
                    service_count += 1
            for char in service.characteristics:
                props = list(char.properties)
                self.logMessage.emit(f"{name} [{address}] char {char.uuid} props={props}")

                # Choose notify characteristic
                if "notify" in props and notify_uuid is None:
                    notify_uuid = char.uuid

                # Choose write characteristic, but skip 0x2A00 (Device Name)
                if ("write" in props or "write-without-response" in props) and write_uuid is None:
                    # Filter out Device Name (0x2A00) and similar GAP chars
                    if not char.uuid.startswith("00002a00-"):
                        write_uuid = char.uuid
                    else:
                        self.logMessage.emit(
                            f"{name} [{address}] skipping 0x2A00 Device Name as write characteristic"
                        )

                self.logMessage.emit(
                f"{name} [{address}] char {char.uuid} props={props}"
)
                self.logMessage.emit(
                    f"{name} [{address}] service discovery: {service_count} services via {service_discovery_method}"
                )
            else:
                self.logMessage.emit(
                    f"{name} [{address}] no services discovered; cannot auto-select notify/write characteristics"
                )

            # ---- Start notifications if we found a notify characteristic ----
            if notify_uuid is not None:
                async def _notify_wrapper(sender, data):
                    self._handle_notification(address, data)

                try:
                    await client.start_notify(notify_uuid, _notify_wrapper)
                    self.logMessage.emit(
                        f"Started notifications on {notify_uuid} for {name} [{address}]"
                    )
                except Exception as e:
                    self.logMessage.emit(
                        f"Failed to start notify on {notify_uuid} for {name} [{address}]: {e}"
                    )
            else:
                self.logMessage.emit(
                    f"{name} [{address}] no notify characteristic found!"
                )

            # If we didn't see an explicit write char, but we *do* have a notify char,
            # assume it's also writable (common for STM32 P2P).
            if write_uuid is None and notify_uuid is not None:
                write_uuid = notify_uuid
                self.logMessage.emit(
                    f"{name} [{address}] no separate write char; using notify UUID as write: {write_uuid}"
                )

            # ---- Store session ----
            session = BleSession(
                address=address,
                name=name,
                client=client,
                notify_char_uuid=notify_uuid,
                write_char_uuid=write_uuid,
            )
            self._sessions[address] = session

            self.logMessage.emit(
                f"{name} [{address}] final notify_char_uuid={notify_uuid}, write_char_uuid={write_uuid}"
            )
            self.connected.emit(address)

        except Exception as e:
            self.logMessage.emit(f"Failed to connect to {name} [{address}]: {e}")
            try:
                await client.disconnect()
            except Exception:
                pass



    def disconnect_device(self, address: str):
        """Disconnect a specific device."""
        if address not in self._sessions:
            self.logMessage.emit(f"No active session for {address}")
            return
        self._submit(self._disconnect_async(address))

    async def _disconnect_async(self, address: str):
        session = self._sessions.get(address)
        if not session:
            return
        name = session.name
        try:
            if session.notify_char_uuid:
                try:
                    await session.client.stop_notify(session.notify_char_uuid)
                except Exception as e:
                    self.logMessage.emit(f"Error stopping notify for {name}: {e}")

            try:
                await session.client.disconnect()
            except Exception as e:
                self.logMessage.emit(f"Error disconnecting {name}: {e}")
        finally:
            self._sessions.pop(address, None)
            self.logMessage.emit(f"Disconnected from {name} [{address}]")
            self.disconnected.emit(address)

    def disconnect_all(self):
        """Disconnect all devices."""
        for addr in list(self._sessions.keys()):
            self.disconnect_device(addr)

    # === Commands ===

    def send_text_command(self, address: str, command: str):
        """Send a plain-text command (e.g. 'temp amb') to a device."""
        session = self._sessions.get(address)
        if not session:
            self.logMessage.emit(f"Cannot send command, not connected to {address}")
            return
        if not session.write_char_uuid:
            self.logMessage.emit(f"No write characteristic for {address}")
            return
        data = command.encode("utf-8")
        self.logMessage.emit(f"Sending '{command}' to {session.name} [{address}]")
        self._submit(self._write_async(session.client, session.write_char_uuid, data))

    async def _write_async(self, client: BleakClient, char_uuid: str, data: bytes):
        try:
            await client.write_gatt_char(char_uuid, data)
        except Exception as e:
            self.logMessage.emit(f"Error writing to {char_uuid}: {e}")

    def request_temperature(self, address: str):
        """Shortcut to send the 'temp amb' command."""
        self.send_text_command(address, "temp amb")

    # === Notification handling ===

    def _handle_notification(self, address: str, data: bytes):
        """Decode telemetry prefix and emit appropriate signals."""
        if not data:
            self.logMessage.emit(f"Empty notification from {address}")
            return

        prefix = data[0]
        payload = data[1:]
        self.rawTelemetry.emit(address, payload)

        name = self.get_device_name(address)

        if prefix == TELEMETRY_PREFIX_TEMPERATURE:
            self._handle_temperature(address, name, payload)
        elif prefix == TELEMETRY_PREFIX_TEXT_RESPONSE:
            self._handle_text_response(address, name, payload)
        else:
            # For now just log other prefixes; you can expand later.
            self.logMessage.emit(
                f"Telemetry prefix 0x{prefix:02X} from {name} [{address}], {len(payload)} bytes"
            )

    def _handle_temperature(self, address: str, dev_name: str, payload: bytes):
        amb = float("nan")
        mcu = float("nan")

        try:
            if len(payload) == 8:
                amb, mcu = struct.unpack("<ff", payload)
                self.logMessage.emit(
                    f"Temperature from {dev_name} [{address}]: "
                    f"Ambient={amb:.2f} °C, MCU={mcu:.2f} °C"
                )
            elif len(payload) == 4:
                (amb,) = struct.unpack("<f", payload)
                self.logMessage.emit(
                    f"Temperature from {dev_name} [{address}]: {amb:.2f} °C"
                )
            else:
                self.logMessage.emit(
                    f"Invalid temperature payload from {dev_name} [{address}] "
                    f"len={len(payload)}"
                )
        except struct.error as e:
            self.logMessage.emit(
                f"Failed to parse temperature from {dev_name} [{address}]: {e}"
            )

        self.temperatureReceived.emit(address, amb, mcu)

    def _handle_text_response(self, address: str, dev_name: str, payload: bytes):
        try:
            text = payload.decode("utf-8", errors="ignore").strip()
            if text:
                self.logMessage.emit(
                    f"Text from {dev_name} [{address}]: {text}"
                )
            else:
                self.logMessage.emit(
                    f"Empty text response from {dev_name} [{address}]"
                )
        except Exception as e:
            self.logMessage.emit(
                f"Failed to decode text response from {dev_name} [{address}]: {e}"
            )
