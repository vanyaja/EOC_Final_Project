"""Live scrolling plot widget.

Two stacked pyqtgraph plots:

    Top    - filtered signal in white, baseline in muted grey.
             Lets the user see absolute level and slow drift.

    Bottom - deviation = filtered - baseline. Horizontal dashed lines mark
             the left/right entry thresholds and the return-to-neutral
             dead zone. This is what the classifier actually sees.

Both plots share an X axis (sample index converted to seconds). Data
arrives sample-by-sample but we redraw at a fixed 30 Hz to keep CPU usage
low. Internally we keep a numpy ring buffer of the most recent ~10 s.
"""

from __future__ import annotations

from typing import Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget


# Make pyqtgraph use our dark theme
pg.setConfigOption("background", "#1c1f24")
pg.setConfigOption("foreground", "#b8c0cc")
pg.setConfigOption("antialias", True)


class LivePlot(QWidget):
    def __init__(
        self,
        sample_rate_hz: float = 500.0,
        history_seconds: float = 10.0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)

        self.fs = float(sample_rate_hz)
        self.history_seconds = float(history_seconds)
        self.buf_len = int(self.fs * self.history_seconds)

        self._raw_buf      = np.zeros(self.buf_len, dtype=np.float64)
        self._filt_buf     = np.zeros(self.buf_len, dtype=np.float64)
        self._base_buf     = np.zeros(self.buf_len, dtype=np.float64)
        self._dev_buf      = np.zeros(self.buf_len, dtype=np.float64)
        self._t_buf        = np.linspace(
            -self.history_seconds, 0.0, self.buf_len, dtype=np.float64
        )
        self._fill_count = 0
        self._dirty = False

        self._left_threshold:  Optional[float] = None
        self._right_threshold: Optional[float] = None
        self._return_threshold: Optional[float] = None

        # ---------- Layout ----------
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._top_plot = pg.PlotWidget()
        self._top_plot.setLabel("left", "Filtered (mV)")
        self._top_plot.showGrid(x=True, y=True, alpha=0.15)
        self._top_plot.getViewBox().setMouseEnabled(x=False, y=False)
        self._top_plot.hideButtons()
        self._filt_curve = self._top_plot.plot(
            self._t_buf, self._filt_buf,
            pen=pg.mkPen("#e6e6e6", width=1.5),
        )
        self._base_curve = self._top_plot.plot(
            self._t_buf, self._base_buf,
            pen=pg.mkPen("#7a818c", width=1.0, style=Qt.DashLine),
        )
        layout.addWidget(self._top_plot, stretch=1)

        self._bot_plot = pg.PlotWidget()
        self._bot_plot.setLabel("left", "Deviation (mV)")
        self._bot_plot.setLabel("bottom", "Time (s)")
        self._bot_plot.showGrid(x=True, y=True, alpha=0.15)
        self._bot_plot.getViewBox().setMouseEnabled(x=False, y=False)
        self._bot_plot.hideButtons()
        self._dev_curve = self._bot_plot.plot(
            self._t_buf, self._dev_buf,
            pen=pg.mkPen("#4dabf7", width=1.5),
        )
        # Threshold lines (initially hidden until calibration is done).
        self._left_line  = pg.InfiniteLine(angle=0, movable=False,
                                           pen=pg.mkPen("#4dabf7", width=1, style=Qt.DashLine))
        self._right_line = pg.InfiniteLine(angle=0, movable=False,
                                           pen=pg.mkPen("#ff8a4d", width=1, style=Qt.DashLine))
        self._return_pos = pg.InfiniteLine(angle=0, movable=False,
                                           pen=pg.mkPen("#5a606a", width=1, style=Qt.DotLine))
        self._return_neg = pg.InfiniteLine(angle=0, movable=False,
                                           pen=pg.mkPen("#5a606a", width=1, style=Qt.DotLine))
        for line in (self._left_line, self._right_line, self._return_pos, self._return_neg):
            self._bot_plot.addItem(line)
            line.hide()
        layout.addWidget(self._bot_plot, stretch=1)

        # Link the X axes so panning the bottom (if ever enabled) follows
        # the top.
        self._bot_plot.setXLink(self._top_plot)
        self._top_plot.setXRange(-self.history_seconds, 0.0, padding=0)
        self._top_plot.setYRange(0.0, 3300.0)
        self._bot_plot.setYRange(-200.0, 200.0)

        # Throttled redraw at ~30 Hz.
        self._redraw_timer = QTimer(self)
        self._redraw_timer.setInterval(33)
        self._redraw_timer.timeout.connect(self._redraw)
        self._redraw_timer.start()

    # ------------------------------------------------------------------
    def reset(self) -> None:
        self._raw_buf.fill(0)
        self._filt_buf.fill(0)
        self._base_buf.fill(0)
        self._dev_buf.fill(0)
        self._fill_count = 0
        self._dirty = True

    def push(
        self,
        raw_mv: float,
        filtered_mv: float,
        baseline_mv: float,
        deviation_mv: float,
    ) -> None:
        # numpy roll-and-overwrite is fast enough at 500 Hz.
        self._raw_buf  = np.roll(self._raw_buf,  -1); self._raw_buf[-1]  = raw_mv
        self._filt_buf = np.roll(self._filt_buf, -1); self._filt_buf[-1] = filtered_mv
        self._base_buf = np.roll(self._base_buf, -1); self._base_buf[-1] = baseline_mv
        self._dev_buf  = np.roll(self._dev_buf,  -1); self._dev_buf[-1]  = deviation_mv
        if self._fill_count < self.buf_len:
            self._fill_count += 1
        self._dirty = True

    def set_thresholds(
        self,
        left: Optional[float],
        right: Optional[float],
        return_t: Optional[float],
    ) -> None:
        self._left_threshold   = left
        self._right_threshold  = right
        self._return_threshold = return_t
        if left is not None:
            self._left_line.setPos(left); self._left_line.show()
        else:
            self._left_line.hide()
        if right is not None:
            self._right_line.setPos(right); self._right_line.show()
        else:
            self._right_line.hide()
        if return_t is not None and return_t > 0:
            self._return_pos.setPos(+return_t); self._return_pos.show()
            self._return_neg.setPos(-return_t); self._return_neg.show()
        else:
            self._return_pos.hide()
            self._return_neg.hide()

    # ------------------------------------------------------------------
    def _redraw(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        self._filt_curve.setData(self._t_buf, self._filt_buf)
        self._base_curve.setData(self._t_buf, self._base_buf)
        self._dev_curve.setData(self._t_buf, self._dev_buf)

        # Auto-scale the deviation plot to keep recent activity in view but
        # never collapse below ±50 mV (so noise doesn't fill the screen).
        if self._fill_count > 100:
            recent = self._dev_buf[-self._fill_count:]
            mx = max(50.0, float(np.max(np.abs(recent))) * 1.4)
            self._bot_plot.setYRange(-mx, mx)
            top_recent = self._filt_buf[-self._fill_count:]
            t_lo = float(np.min(top_recent))
            t_hi = float(np.max(top_recent))
            margin = max(50.0, (t_hi - t_lo) * 0.2)
            self._top_plot.setYRange(t_lo - margin, t_hi + margin)
