"""Main application window.

Composes the serial worker, signal processor, classifier, calibration,
cursor controller, logger and live plot into one screen.

Layout:
    +-------------------------+--------------------------------+
    | Control column          | Live plots                     |
    | - connection            | - filtered + baseline (top)    |
    | - state display         | - deviation + thresholds (bot) |
    | - calibration           |                                |
    | - cursor control        |                                |
    | - logging               |                                |
    +-------------------------+--------------------------------+
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QMainWindow, QMessageBox, QProgressBar, QPushButton, QSizePolicy,
    QSlider, QStatusBar, QVBoxLayout, QWidget,
)

from ..calibration import CalPhase, Calibration
from ..classifier import Classifier, ClassifierConfig, GazeState
from ..cursor_controller import CursorController, CursorConfig
from ..logger import CsvLogger
from ..serial_worker import (Sample, SerialWorker, list_serial_ports,
                              make_worker_thread)
from ..signal_processor import SignalProcessor
from .plot_widget import LivePlot
from .style import DARK_STYLESHEET


CALIBRATION_PHASE_SECONDS = 5


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("EOG Cursor — prototype")
        self.resize(1280, 780)
        self.setStyleSheet(DARK_STYLESHEET)

        # ---------- Backend objects ----------
        self.processor    = SignalProcessor(sample_rate_hz=500.0)
        self.classifier   = Classifier()
        self.cursor       = CursorController(CursorConfig(speed_px_per_s=350.0))
        self.cal          = Calibration()
        self.csv_logger   = CsvLogger()
        self.worker:        Optional[SerialWorker] = None
        self.worker_thread: Optional["QThread"]    = None  # type: ignore[name-defined]

        # Calibration phase timer (drives the 5-second phase advances)
        self._cal_timer = QTimer(self)
        self._cal_timer.setSingleShot(True)
        self._cal_timer.timeout.connect(self._on_cal_phase_timeout)
        self._cal_phase_remaining = QTimer(self)
        self._cal_phase_remaining.setInterval(100)
        self._cal_phase_remaining.timeout.connect(self._on_cal_progress_tick)
        self._cal_phase_started_at: float = 0.0

        # Cursor controller tick (60 Hz)
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(16)
        self._cursor_timer.timeout.connect(self.cursor.tick)
        self._cursor_timer.start()

        # ---------- UI ----------
        self._build_ui()
        self._refresh_ports()

        self.statusBar().showMessage("Ready. Select a port and click Connect.")

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget(self)
        root = QHBoxLayout(central)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(14)

        # ---------- Left column: controls ----------
        left = QVBoxLayout()
        left.setSpacing(12)
        left.addWidget(self._build_connection_group())
        left.addWidget(self._build_state_group())
        left.addWidget(self._build_calibration_group())
        left.addWidget(self._build_cursor_group())
        left.addWidget(self._build_logging_group())
        left.addStretch(1)

        left_container = QWidget()
        left_container.setLayout(left)
        left_container.setFixedWidth(360)
        root.addWidget(left_container)

        # ---------- Right column: plots ----------
        self.plot = LivePlot(sample_rate_hz=500.0, history_seconds=10.0)
        root.addWidget(self.plot, stretch=1)

        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar(self))

    # -- connection ---------------------------------------------------------
    def _build_connection_group(self) -> QGroupBox:
        box = QGroupBox("Connection")
        layout = QGridLayout(box)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(8)

        layout.addWidget(QLabel("Port"), 0, 0)
        self.cmb_port = QComboBox()
        self.cmb_port.setMinimumWidth(180)
        layout.addWidget(self.cmb_port, 0, 1, 1, 2)

        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.clicked.connect(self._refresh_ports)
        layout.addWidget(self.btn_refresh, 0, 3)

        layout.addWidget(QLabel("Baud"), 1, 0)
        self.cmb_baud = QComboBox()
        for b in ("115200", "230400", "460800", "921600"):
            self.cmb_baud.addItem(b)
        layout.addWidget(self.cmb_baud, 1, 1)

        self.btn_connect = QPushButton("Connect")
        self.btn_connect.setProperty("role", "primary")
        self.btn_connect.clicked.connect(self._on_connect_clicked)
        layout.addWidget(self.btn_connect, 1, 2, 1, 2)

        self.lbl_conn_dot = QLabel("●")
        self.lbl_conn_dot.setObjectName("connDot")
        self.lbl_conn_dot.setStyleSheet("color:#7a818c;")
        self.lbl_conn_status = QLabel("Disconnected")
        self.lbl_conn_status.setProperty("role", "muted")

        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        status_row.addWidget(self.lbl_conn_dot)
        status_row.addWidget(self.lbl_conn_status)
        status_row.addStretch(1)
        wrap = QWidget()
        wrap.setLayout(status_row)
        layout.addWidget(wrap, 2, 0, 1, 4)

        return box

    # -- state --------------------------------------------------------------
    def _build_state_group(self) -> QGroupBox:
        box = QGroupBox("Current state")
        layout = QVBoxLayout(box)
        layout.setSpacing(6)

        self.lbl_state = QLabel("NEUTRAL")
        self.lbl_state.setObjectName("stateNeutral")
        self.lbl_state.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.lbl_state)

        self.lbl_state_detail = QLabel("Deviation: —")
        self.lbl_state_detail.setAlignment(Qt.AlignCenter)
        self.lbl_state_detail.setProperty("role", "muted")
        layout.addWidget(self.lbl_state_detail)

        return box

    # -- calibration --------------------------------------------------------
    def _build_calibration_group(self) -> QGroupBox:
        box = QGroupBox("Calibration")
        layout = QVBoxLayout(box)
        layout.setSpacing(8)

        self.lbl_cal_instructions = QLabel(
            "Calibration takes 15 seconds.\n"
            "You will be asked to look straight, then left, then right."
        )
        self.lbl_cal_instructions.setWordWrap(True)
        self.lbl_cal_instructions.setProperty("role", "muted")
        layout.addWidget(self.lbl_cal_instructions)

        self.cal_progress = QProgressBar()
        self.cal_progress.setRange(0, 100)
        self.cal_progress.setValue(0)
        self.cal_progress.setTextVisible(False)
        layout.addWidget(self.cal_progress)

        btn_row = QHBoxLayout()
        self.btn_calibrate = QPushButton("Start calibration")
        self.btn_calibrate.setProperty("role", "primary")
        self.btn_calibrate.clicked.connect(self._on_calibrate_clicked)
        self.btn_calibrate.setEnabled(False)
        btn_row.addWidget(self.btn_calibrate)
        layout.addLayout(btn_row)

        self.lbl_cal_result = QLabel("No calibration yet")
        self.lbl_cal_result.setProperty("role", "muted")
        self.lbl_cal_result.setWordWrap(True)
        layout.addWidget(self.lbl_cal_result)

        return box

    # -- cursor -------------------------------------------------------------
    def _build_cursor_group(self) -> QGroupBox:
        box = QGroupBox("Cursor control")
        layout = QGridLayout(box)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(8)

        self.chk_cursor_enable = QCheckBox("Enable cursor movement")
        self.chk_cursor_enable.setEnabled(False)
        self.chk_cursor_enable.toggled.connect(self._on_cursor_toggled)
        layout.addWidget(self.chk_cursor_enable, 0, 0, 1, 3)

        layout.addWidget(QLabel("Speed"), 1, 0)
        self.sld_speed = QSlider(Qt.Horizontal)
        self.sld_speed.setRange(50, 1500)
        self.sld_speed.setValue(int(self.cursor.config.speed_px_per_s))
        self.sld_speed.valueChanged.connect(self._on_speed_changed)
        layout.addWidget(self.sld_speed, 1, 1)
        self.lbl_speed_val = QLabel(f"{int(self.cursor.config.speed_px_per_s)} px/s")
        self.lbl_speed_val.setProperty("role", "muted")
        layout.addWidget(self.lbl_speed_val, 1, 2)

        self.chk_invert = QCheckBox("Invert horizontal")
        self.chk_invert.toggled.connect(self.cursor.set_invert)
        layout.addWidget(self.chk_invert, 2, 0, 1, 3)

        self.btn_estop = QPushButton("EMERGENCY STOP")
        self.btn_estop.setProperty("role", "danger")
        self.btn_estop.clicked.connect(self._on_emergency_stop)
        layout.addWidget(self.btn_estop, 3, 0, 1, 3)

        if not self.cursor.available:
            warn = QLabel(
                "pyautogui not available — cursor control disabled.\n"
                f"({self.cursor.unavailable_reason})"
            )
            warn.setWordWrap(True)
            warn.setStyleSheet("color:#ff8a4d;")
            layout.addWidget(warn, 4, 0, 1, 3)

        return box

    # -- logging ------------------------------------------------------------
    def _build_logging_group(self) -> QGroupBox:
        box = QGroupBox("Logging")
        layout = QVBoxLayout(box)
        layout.setSpacing(6)

        self.chk_log = QCheckBox("Save samples to CSV")
        self.chk_log.toggled.connect(self._on_log_toggled)
        layout.addWidget(self.chk_log)

        self.lbl_log_path = QLabel("Logging off")
        self.lbl_log_path.setProperty("role", "muted")
        self.lbl_log_path.setWordWrap(True)
        layout.addWidget(self.lbl_log_path)

        return box

    # ------------------------------------------------------------------ slots
    @Slot()
    def _refresh_ports(self) -> None:
        current = self.cmb_port.currentText()
        self.cmb_port.clear()
        for device, desc in list_serial_ports():
            self.cmb_port.addItem(f"{device}  -  {desc}", userData=device)
        if current:
            idx = self.cmb_port.findText(current, Qt.MatchStartsWith)
            if idx >= 0:
                self.cmb_port.setCurrentIndex(idx)

    @Slot()
    def _on_connect_clicked(self) -> None:
        if self.worker is not None:
            self._disconnect()
            return
        device = self.cmb_port.currentData()
        if not device:
            QMessageBox.warning(self, "No port", "Choose a serial port first.")
            return
        baud = int(self.cmb_baud.currentText())
        self._connect(device, baud)

    def _connect(self, device: str, baud: int) -> None:
        self.processor.reset()
        self.plot.reset()

        self.worker = SerialWorker()
        self.worker.configure(device, baud)
        self.worker.sample_received.connect(self._on_sample)
        self.worker.info_message.connect(self._on_info)
        self.worker.error_message.connect(self._on_error)
        self.worker.connected.connect(self._on_connected)
        self.worker.disconnected.connect(self._on_disconnected)
        self.worker_thread = make_worker_thread(self.worker)
        self.worker_thread.start()
        self.btn_connect.setText("Disconnect")
        self.btn_connect.setProperty("role", "danger")
        self._restyle(self.btn_connect)

    def _disconnect(self) -> None:
        if self.worker is None:
            return
        self.worker.send_command("STOP")
        self.worker.request_stop()
        # The thread will quit when SerialWorker.run returns.

    @Slot(str)
    def _on_connected(self, port: str) -> None:
        self.lbl_conn_dot.setStyleSheet("color:#3ec97c;")
        self.lbl_conn_status.setText(f"Connected to {port}")
        self.lbl_conn_status.setProperty("role", "")
        self._restyle(self.lbl_conn_status)
        self.btn_calibrate.setEnabled(True)
        self.statusBar().showMessage(f"Connected to {port}. Starting stream…")
        # Auto-start the stream so the user sees data immediately.
        if self.worker is not None:
            self.worker.send_command("START")

    @Slot()
    def _on_disconnected(self) -> None:
        self.lbl_conn_dot.setStyleSheet("color:#7a818c;")
        self.lbl_conn_status.setText("Disconnected")
        self.lbl_conn_status.setProperty("role", "muted")
        self._restyle(self.lbl_conn_status)
        self.btn_connect.setText("Connect")
        self.btn_connect.setProperty("role", "primary")
        self._restyle(self.btn_connect)
        self.btn_calibrate.setEnabled(False)
        self.chk_cursor_enable.setEnabled(False)
        self.chk_cursor_enable.setChecked(False)
        self.statusBar().showMessage("Disconnected")
        if self.worker_thread is not None:
            self.worker_thread.wait(2000)
        self.worker = None
        self.worker_thread = None

    @Slot(str)
    def _on_info(self, msg: str) -> None:
        self.statusBar().showMessage(msg, 4000)

    @Slot(str)
    def _on_error(self, msg: str) -> None:
        self.statusBar().showMessage(f"ERROR: {msg}", 6000)

    # ------------------------------------------------------------------ data
    @Slot(object)
    def _on_sample(self, sample: Sample) -> None:
        processed = self.processor.process(
            index=sample.index,
            raw_mv=float(sample.millivolts),
            host_time=sample.host_time,
        )

        # Plot it
        self.plot.push(
            raw_mv=processed.raw_mv,
            filtered_mv=processed.filtered_mv,
            baseline_mv=processed.baseline_mv,
            deviation_mv=processed.deviation_mv,
        )

        # Calibration
        if self.cal.phase != CalPhase.IDLE and self.cal.phase != CalPhase.COMPLETE:
            self.cal.feed(processed.deviation_mv)

        # Classify
        result = self.classifier.update(processed.deviation_mv, sample.host_time)
        if result.state_changed:
            self._update_state_label(result.state)
        self.cursor.update_state(result.state)

        # Live deviation readout
        self.lbl_state_detail.setText(f"Deviation: {processed.deviation_mv:+.1f} mV")

        # Logging
        if self.csv_logger.is_open:
            self.csv_logger.write(processed, result.state)

    # ------------------------------------------------------------------ calibration
    @Slot()
    def _on_calibrate_clicked(self) -> None:
        if self.worker is None:
            return
        self.cal.start()
        self._begin_cal_phase("Look STRAIGHT AHEAD at the centre target")

    def _begin_cal_phase(self, instruction: str) -> None:
        self.lbl_cal_instructions.setText(instruction)
        self.cal_progress.setValue(0)
        self.btn_calibrate.setEnabled(False)
        self._cal_phase_started_at = self._mono_now()
        self._cal_timer.start(CALIBRATION_PHASE_SECONDS * 1000)
        self._cal_phase_remaining.start()

    def _on_cal_progress_tick(self) -> None:
        elapsed = self._mono_now() - self._cal_phase_started_at
        pct = min(100, int(100 * elapsed / CALIBRATION_PHASE_SECONDS))
        self.cal_progress.setValue(pct)

    def _on_cal_phase_timeout(self) -> None:
        self._cal_phase_remaining.stop()
        self.cal_progress.setValue(100)
        new_phase = self.cal.advance_phase()
        if new_phase == CalPhase.LEFT:
            self._begin_cal_phase("Now look as far LEFT as you comfortably can. Hold it.")
        elif new_phase == CalPhase.RIGHT:
            self._begin_cal_phase("Now look as far RIGHT as you comfortably can. Hold it.")
        elif new_phase == CalPhase.COMPLETE:
            self._finalize_calibration()

    def _finalize_calibration(self) -> None:
        result = self.cal.result
        self.btn_calibrate.setEnabled(True)
        if result is None or not result.valid:
            txt = "Calibration FAILED."
            if result and result.notes:
                txt += "\n" + result.notes
            self.lbl_cal_result.setText(txt)
            self.lbl_cal_instructions.setText(
                "Try again. Make sure the electrodes are well attached and "
                "you can see clear left/right deflections in the deviation plot."
            )
            self.classifier.config = None  # type: ignore[assignment]
            self.plot.set_thresholds(None, None, None)
            return

        cfg = ClassifierConfig(
            left_threshold=result.left_threshold,
            right_threshold=result.right_threshold,
            return_threshold=result.return_threshold,
        )
        self.classifier.config = cfg
        self.plot.set_thresholds(
            cfg.left_threshold, cfg.right_threshold, cfg.return_threshold
        )
        self.lbl_cal_result.setText(
            f"Calibrated  •  noise σ={result.neutral_std:.1f} mV\n"
            f"left peak {result.left_peak:+.0f} mV → enter {cfg.left_threshold:+.0f} mV\n"
            f"right peak {result.right_peak:+.0f} mV → enter {cfg.right_threshold:+.0f} mV\n"
            f"return inside ±{cfg.return_threshold:.0f} mV"
        )
        self.lbl_cal_instructions.setText(
            "Calibration complete. You can now enable cursor control."
        )
        if self.cursor.available:
            self.chk_cursor_enable.setEnabled(True)

    # ------------------------------------------------------------------ cursor
    @Slot(bool)
    def _on_cursor_toggled(self, on: bool) -> None:
        if on:
            if not self.cursor.enable():
                self.chk_cursor_enable.setChecked(False)
                QMessageBox.warning(
                    self, "Cursor unavailable",
                    "pyautogui could not be initialised on this system."
                )
        else:
            self.cursor.disable()

    @Slot(int)
    def _on_speed_changed(self, value: int) -> None:
        self.cursor.set_speed(float(value))
        self.lbl_speed_val.setText(f"{value} px/s")

    @Slot()
    def _on_emergency_stop(self) -> None:
        self.cursor.emergency_stop()
        self.chk_cursor_enable.setChecked(False)
        self.statusBar().showMessage("EMERGENCY STOP", 4000)

    # ------------------------------------------------------------------ logging
    @Slot(bool)
    def _on_log_toggled(self, on: bool) -> None:
        if on:
            try:
                path = self.csv_logger.open()
                self.lbl_log_path.setText(f"Logging to: {path}")
            except OSError as exc:
                self.chk_log.setChecked(False)
                QMessageBox.warning(self, "Logging failed", str(exc))
        else:
            self.csv_logger.close()
            self.lbl_log_path.setText("Logging off")

    # ------------------------------------------------------------------ helpers
    def _update_state_label(self, state: GazeState) -> None:
        if state == GazeState.NEUTRAL:
            self.lbl_state.setText("NEUTRAL"); self.lbl_state.setObjectName("stateNeutral")
        elif state == GazeState.LEFT:
            self.lbl_state.setText("◀  LEFT"); self.lbl_state.setObjectName("stateLeft")
        elif state == GazeState.RIGHT:
            self.lbl_state.setText("RIGHT  ▶"); self.lbl_state.setObjectName("stateRight")
        self._restyle(self.lbl_state)

    @staticmethod
    def _restyle(widget: QWidget) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()

    @staticmethod
    def _mono_now() -> float:
        import time
        return time.monotonic()

    # ------------------------------------------------------------------ close
    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self.cursor.emergency_stop()
        if self.csv_logger.is_open:
            self.csv_logger.close()
        if self.worker is not None:
            self.worker.send_command("STOP")
            self.worker.request_stop()
        if self.worker_thread is not None:
            self.worker_thread.wait(2000)
        super().closeEvent(event)
