"""Calibration logic for the EOG classifier.

A calibration session walks the user through three phases:

    1. NEUTRAL  - look straight ahead, collect baseline noise
    2. LEFT     - hold gaze left, collect peak left deviations
    3. RIGHT    - hold gaze right, collect peak right deviations

From the collected statistics we derive:

    * left_threshold   - signed deviation that means "definitely left"
    * right_threshold  - signed deviation that means "definitely right"
    * return_threshold - magnitude below which we count the user as
                         being back at neutral (provides hysteresis)

Threshold formula
-----------------
We take the median of the held-gaze deviations as the "true" target peak
(robust to blinks and small movements during the hold) and set the entry
threshold at 40 % of that value. The return threshold is set at 20 % of
the smaller of the two entry thresholds. These factors are reasonable
defaults for a first prototype and can be tuned in the settings later.

The calibration object is *passive* with respect to timing - the GUI
ticks it forward by calling advance_phase() at the right moments. The
class only stores samples and computes stats.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from statistics import median
from typing import Optional


class CalPhase(Enum):
    IDLE      = auto()
    NEUTRAL   = auto()
    LEFT      = auto()
    RIGHT     = auto()
    COMPLETE  = auto()


@dataclass
class CalibrationResult:
    neutral_mean: float
    neutral_std: float
    left_peak: float        # signed (typically negative if looking left)
    right_peak: float       # signed
    left_threshold: float   # signed entry threshold
    right_threshold: float  # signed entry threshold
    return_threshold: float # magnitude
    sample_count: int
    valid: bool
    notes: str = ""


@dataclass
class _PhaseBuffer:
    samples: list[float] = field(default_factory=list)

    def add(self, v: float) -> None:
        self.samples.append(v)

    def clear(self) -> None:
        self.samples.clear()

    def __len__(self) -> int:
        return len(self.samples)


class Calibration:
    """Manages a calibration session.

    Typical use:
        cal = Calibration()
        cal.start()                       # transitions IDLE -> NEUTRAL
        # for each sample arriving during the NEUTRAL phase:
        cal.feed(deviation_mv)
        # GUI timer fires:
        cal.advance_phase()              # NEUTRAL -> LEFT
        # ... and so on
        result = cal.compute()
    """

    def __init__(
        self,
        entry_fraction: float = 0.40,
        return_fraction: float = 0.20,
        min_samples_per_phase: int = 100,
    ) -> None:
        self.entry_fraction = entry_fraction
        self.return_fraction = return_fraction
        self.min_samples_per_phase = min_samples_per_phase

        self._phase: CalPhase = CalPhase.IDLE
        self._neutral = _PhaseBuffer()
        self._left    = _PhaseBuffer()
        self._right   = _PhaseBuffer()
        self._result: Optional[CalibrationResult] = None

    # ------------------------------------------------------------------ state
    @property
    def phase(self) -> CalPhase:
        return self._phase

    @property
    def result(self) -> Optional[CalibrationResult]:
        return self._result

    def reset(self) -> None:
        self._neutral.clear()
        self._left.clear()
        self._right.clear()
        self._phase = CalPhase.IDLE
        self._result = None

    def start(self) -> None:
        self.reset()
        self._phase = CalPhase.NEUTRAL

    def advance_phase(self) -> CalPhase:
        """Move to the next phase. Returns the new phase."""
        if   self._phase == CalPhase.NEUTRAL:
            self._phase = CalPhase.LEFT
        elif self._phase == CalPhase.LEFT:
            self._phase = CalPhase.RIGHT
        elif self._phase == CalPhase.RIGHT:
            self._phase = CalPhase.COMPLETE
            self._result = self.compute()
        return self._phase

    def feed(self, deviation_mv: float) -> None:
        """Record a sample into the currently active phase buffer."""
        if   self._phase == CalPhase.NEUTRAL: self._neutral.add(deviation_mv)
        elif self._phase == CalPhase.LEFT:    self._left.add(deviation_mv)
        elif self._phase == CalPhase.RIGHT:   self._right.add(deviation_mv)

    # ------------------------------------------------------------------ compute
    def compute(self) -> CalibrationResult:
        """Derive thresholds from the collected buffers."""
        if (len(self._neutral) < self.min_samples_per_phase
            or len(self._left)  < self.min_samples_per_phase
            or len(self._right) < self.min_samples_per_phase):
            return CalibrationResult(
                neutral_mean=0.0, neutral_std=0.0,
                left_peak=0.0, right_peak=0.0,
                left_threshold=0.0, right_threshold=0.0,
                return_threshold=0.0,
                sample_count=len(self._neutral) + len(self._left) + len(self._right),
                valid=False,
                notes="Not enough samples collected for one or more phases",
            )

        n_mean = sum(self._neutral.samples) / len(self._neutral)
        n_var  = sum((x - n_mean) ** 2 for x in self._neutral.samples) / len(self._neutral)
        n_std  = n_var ** 0.5

        # Use median of the central 50 % to find a robust "held gaze" value.
        left_peak  = median(self._left.samples)
        right_peak = median(self._right.samples)

        # Compute thresholds. Note that left typically gives one sign and
        # right the other; we don't assume which is which - we honour the
        # signs measured.
        left_threshold  = self.entry_fraction * left_peak
        right_threshold = self.entry_fraction * right_peak

        # Sanity check: the two thresholds should be comfortably above noise.
        # If a held-gaze peak is buried in noise the calibration is invalid.
        noise_floor = max(3.0 * n_std, 5.0)  # mV
        valid = (abs(left_peak)  > noise_floor
                 and abs(right_peak) > noise_floor
                 and (left_peak * right_peak) < 0.0)  # opposite signs

        return_threshold = self.return_fraction * min(
            abs(left_threshold), abs(right_threshold)
        )

        notes = ""
        if not valid:
            notes = (f"Held gaze deviations too small relative to noise "
                     f"(noise_floor={noise_floor:.1f} mV, "
                     f"left={left_peak:.1f}, right={right_peak:.1f})")

        return CalibrationResult(
            neutral_mean=n_mean,
            neutral_std=n_std,
            left_peak=left_peak,
            right_peak=right_peak,
            left_threshold=left_threshold,
            right_threshold=right_threshold,
            return_threshold=return_threshold,
            sample_count=len(self._neutral) + len(self._left) + len(self._right),
            valid=valid,
            notes=notes,
        )
