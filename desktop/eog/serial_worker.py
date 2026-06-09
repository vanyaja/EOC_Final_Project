"""Serial acquisition worker.

Runs in its own QThread, reads line-based CSV records from the Teensy
firmware, parses them, and emits Qt signals to whoever is listening
(typically the main window for plotting / processing).

Wire format from firmware (one record per line, terminated by \\n):
    D,<idx>,<raw>,<mv>      data sample
    S,<key>,<value>         status response
    I,<message>             info / acknowledgement
    E,<message>             error message

The worker also exposes thread-safe send_command() so the GUI can issue
commands like START/STOP without blocking on serial I/O itself.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

import serial
import serial.tools.list_ports
from PySide6.QtCore import QObject, QThread, Signal, QMutex, QMutexLocker


@dataclass
class Sample:
    """One acquired sample from the Teensy."""
    index: int
    raw: int
    millivolts: int
    host_time: float  # PC monotonic timestamp at receive


def list_serial_ports() -> list[tuple[str, str]]:
    """Return [(device, description), ...] for every available serial port."""
    ports = []
    for p in serial.tools.list_ports.comports():
        desc = p.description or ""
        ports.append((p.device, desc))
    return ports


class SerialWorker(QObject):
    """QObject that owns the serial port and parses incoming records.

    Move this to a QThread before calling start(). All signals are emitted
    from the worker thread; Qt's queued connections deliver them safely to
    the GUI thread.
    """

    sample_received = Signal(Sample)
    info_message    = Signal(str)
    error_message   = Signal(str)
    status_field    = Signal(str, str)   # key, value
    connected       = Signal(str)        # port device name
    disconnected    = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._port: Optional[serial.Serial] = None
        self._port_name: Optional[str] = None
        self._baud: int = 115200
        self._stop_requested = False
        self._tx_mutex = QMutex()
        self._rx_buffer = bytearray()

    # ------------------------------------------------------------------ API

    def configure(self, port: str, baud: int = 115200) -> None:
        """Set port and baud (call before start)."""
        self._port_name = port
        self._baud = baud

    def request_stop(self) -> None:
        """Ask the run loop to exit cleanly. Thread-safe."""
        self._stop_requested = True

    def send_command(self, cmd: str) -> bool:
        """Send a single line command to the firmware. Thread-safe.

        Returns True if the bytes were written, False if the port is not
        currently open. Does not block waiting for a response - responses
        arrive asynchronously through info_message / error_message signals.
        """
        with QMutexLocker(self._tx_mutex):
            if self._port is None or not self._port.is_open:
                return False
            try:
                if not cmd.endswith("\n"):
                    cmd = cmd + "\n"
                self._port.write(cmd.encode("ascii", errors="ignore"))
                self._port.flush()
                return True
            except (serial.SerialException, OSError) as exc:
                self.error_message.emit(f"send failed: {exc}")
                return False

    # ------------------------------------------------------------------ run

    def run(self) -> None:
        """Main thread entry point. Opens the port, reads until stop."""
        if not self._port_name:
            self.error_message.emit("No serial port configured")
            return

        try:
            self._port = serial.Serial(
                port=self._port_name,
                baudrate=self._baud,
                timeout=0.05,        # short timeout so we can check stop flag
                write_timeout=0.5,
            )
        except (serial.SerialException, OSError) as exc:
            self.error_message.emit(f"Failed to open {self._port_name}: {exc}")
            return

        # Many USB CDC ports need a brief settling delay after open before
        # they reliably accept writes. The Teensy is generally fine but a
        # short pause helps with cheap USB hubs.
        time.sleep(0.15)
        try:
            self._port.reset_input_buffer()
        except serial.SerialException:
            pass

        self.connected.emit(self._port_name)
        self.info_message.emit(f"Opened {self._port_name} @ {self._baud}")

        # Identify the firmware so the user knows it's the right device.
        self.send_command("ID")
        self.send_command("STATUS")

        try:
            self._read_loop()
        finally:
            try:
                with QMutexLocker(self._tx_mutex):
                    if self._port and self._port.is_open:
                        self._port.close()
            except Exception:
                pass
            self._port = None
            self.disconnected.emit()

    def _read_loop(self) -> None:
        while not self._stop_requested:
            try:
                chunk = self._port.read(512) if self._port else b""
            except (serial.SerialException, OSError) as exc:
                self.error_message.emit(f"read failed: {exc}")
                break
            if chunk:
                self._rx_buffer.extend(chunk)
                self._drain_lines()
            else:
                # Idle. Yield briefly so we don't burn CPU when nothing arrives.
                # 1 ms is short enough that 500 Hz streaming never backs up.
                time.sleep(0.001)

    # ------------------------------------------------------------------ parse

    def _drain_lines(self) -> None:
        """Pull complete \\n-terminated lines from the rx buffer and dispatch."""
        while True:
            nl = self._rx_buffer.find(b"\n")
            if nl < 0:
                break
            raw_line = bytes(self._rx_buffer[:nl])
            del self._rx_buffer[: nl + 1]
            line = raw_line.decode("ascii", errors="ignore").strip()
            if not line:
                continue
            self._dispatch(line)

    def _dispatch(self, line: str) -> None:
        # Records always start with a single-letter tag and a comma.
        if len(line) < 2 or line[1] != ",":
            return
        tag = line[0]
        body = line[2:]
        if tag == "D":
            self._handle_data(body)
        elif tag == "I":
            self.info_message.emit(body)
        elif tag == "E":
            self.error_message.emit(body)
        elif tag == "S":
            parts = body.split(",", 1)
            if len(parts) == 2:
                self.status_field.emit(parts[0], parts[1])

    def _handle_data(self, body: str) -> None:
        # body = "<idx>,<raw>,<mv>"
        parts = body.split(",")
        if len(parts) != 3:
            return
        try:
            idx = int(parts[0])
            raw = int(parts[1])
            mv  = int(parts[2])
        except ValueError:
            return
        self.sample_received.emit(Sample(
            index=idx,
            raw=raw,
            millivolts=mv,
            host_time=time.monotonic(),
        ))


def make_worker_thread(worker: SerialWorker) -> QThread:
    """Move a SerialWorker into a fresh QThread and wire start/finish."""
    thread = QThread()
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.disconnected.connect(thread.quit)
    return thread
