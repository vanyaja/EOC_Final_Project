"""Signal processing for EOG.

This module is the analytical heart of the system. It receives raw ADC
samples (in millivolts) one at a time and produces a processed signal that
the classifier can threshold reliably.

Pipeline:
    raw_mv -> notch filter (50 Hz) -> low-pass filter (~10 Hz)
           -> baseline tracker (slow EMA with deadband)
           -> deviation = filtered - baseline
           -> emitted to classifier and plot

Design decisions
----------------
* IIR biquad filters in second-order sections (SOS) form. Designed once at
  construction time using scipy.signal. Sample-by-sample state is held in
  numpy arrays so we can call sosfilt incrementally without losing
  continuity between samples.

* Notch at 50 Hz (UK mains) with Q=30. The analogue front-end already
  attenuates above 34 Hz but a digital notch is cheap insurance against any
  residual mains pickup, especially when the laptop is plugged in.

* Low-pass at 10 Hz, 4th order Butterworth. EOG saccade content is well
  below 10 Hz; smoothing here makes the classifier insensitive to
  high-frequency artefacts (electrode pop, EMG, jitter).

* Baseline tracker is an exponential moving average with a deadband:
      if |sample - baseline| < deadband:
          baseline += alpha_fast * (sample - baseline)
      else:
          baseline += alpha_slow * (sample - baseline)
  Deadband freezes (well, slows) baseline adaptation while the user is
  actively gazing left or right, so a sustained look does not get tracked
  out as drift. When the user returns to centre the baseline catches up.

* Everything is incremental and stateful so it works in real time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy import signal as sp_signal


@dataclass
class ProcessedSample:
    """One sample after the filter chain."""
    index: int
    raw_mv: float
    filtered_mv: float       # after notch + low-pass
    baseline_mv: float       # slow-tracked DC level
    deviation_mv: float      # filtered - baseline (the classifier input)
    host_time: float


class SignalProcessor:
    def __init__(
        self,
        sample_rate_hz: float = 500.0,
        notch_freq_hz: float = 50.0,
        notch_q: float = 30.0,
        lowpass_cutoff_hz: float = 10.0,
        lowpass_order: int = 4,
        baseline_alpha_fast: float = 0.01,
        baseline_alpha_slow: float = 0.0005,
        baseline_deadband_mv: float = 30.0,
    ) -> None:
        self.fs = float(sample_rate_hz)
        self.baseline_alpha_fast = baseline_alpha_fast
        self.baseline_alpha_slow = baseline_alpha_slow
        self.baseline_deadband_mv = baseline_deadband_mv

        # ---- Notch filter (50 Hz mains rejection) -----------------------
        # iirnotch returns b, a; convert to SOS for numerical stability.
        b_notch, a_notch = sp_signal.iirnotch(
            w0=notch_freq_hz / (self.fs / 2.0),
            Q=notch_q,
        )
        self._notch_sos = sp_signal.tf2sos(b_notch, a_notch)
        self._notch_zi = sp_signal.sosfilt_zi(self._notch_sos)

        # ---- Low-pass smoothing (10 Hz Butterworth) ---------------------
        self._lp_sos = sp_signal.butter(
            lowpass_order,
            lowpass_cutoff_hz / (self.fs / 2.0),
            btype="low",
            output="sos",
        )
        self._lp_zi = sp_signal.sosfilt_zi(self._lp_sos)

        # ---- Baseline tracker -------------------------------------------
        self._baseline: Optional[float] = None
        self._warmup_samples = int(self.fs * 0.5)  # 500 ms warmup
        self._warmup_count = 0
        self._warmup_accum = 0.0

    # ------------------------------------------------------------------
    def reset(self) -> None:
        """Reset filter state and baseline. Call when re-streaming."""
        self._notch_zi = sp_signal.sosfilt_zi(self._notch_sos)
        self._lp_zi    = sp_signal.sosfilt_zi(self._lp_sos)
        self._baseline = None
        self._warmup_count = 0
        self._warmup_accum = 0.0

    # ------------------------------------------------------------------
    def process(self, index: int, raw_mv: float, host_time: float) -> ProcessedSample:
        """Run one sample through the chain. Returns the processed sample."""
        x = np.array([raw_mv], dtype=np.float64)

        # Notch
        y_notch, self._notch_zi = sp_signal.sosfilt(
            self._notch_sos, x, zi=self._notch_zi
        )
        # Low-pass
        y_lp, self._lp_zi = sp_signal.sosfilt(
            self._lp_sos, y_notch, zi=self._lp_zi
        )
        filtered = float(y_lp[0])

        # Baseline tracking
        if self._baseline is None:
            # Average the first half-second to seed the baseline robustly.
            self._warmup_accum += filtered
            self._warmup_count += 1
            if self._warmup_count >= self._warmup_samples:
                self._baseline = self._warmup_accum / self._warmup_count
            baseline = filtered if self._baseline is None else self._baseline
        else:
            err = filtered - self._baseline
            alpha = (
                self.baseline_alpha_fast
                if abs(err) < self.baseline_deadband_mv
                else self.baseline_alpha_slow
            )
            self._baseline += alpha * err
            baseline = self._baseline

        deviation = filtered - baseline

        return ProcessedSample(
            index=index,
            raw_mv=raw_mv,
            filtered_mv=filtered,
            baseline_mv=baseline,
            deviation_mv=deviation,
            host_time=host_time,
        )
