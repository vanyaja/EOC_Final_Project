"""Three-state classifier: NEUTRAL / LEFT / RIGHT.

Takes the deviation signal from SignalProcessor and classifies the user's
gaze using hysteretic thresholds and dwell timing. Designed to be
robust against:

* Blink artefacts          (handled by minimum dwell time)
* Noise spikes             (handled by minimum dwell time)
* Threshold-edge oscillation (handled by hysteresis between entry and
                              return thresholds)

The classifier is sign-aware. Looking left might produce a positive or
negative deviation depending on which electrode is wired to AD620 +IN.
Calibration determines the actual signs, the classifier uses them as-is.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import Optional


class GazeState(Enum):
    NEUTRAL = auto()
    LEFT    = auto()
    RIGHT   = auto()


@dataclass
class ClassifierConfig:
    left_threshold:    float  # signed - sign of "looking left" deviation
    right_threshold:   float  # signed - sign of "looking right" deviation
    return_threshold:  float  # magnitude
    enter_dwell_s:     float = 0.08    # 80 ms minimum past threshold
    return_dwell_s:    float = 0.15    # 150 ms back inside dead zone


@dataclass
class ClassificationResult:
    state: GazeState
    deviation: float
    state_changed: bool


class Classifier:
    def __init__(self, config: Optional[ClassifierConfig] = None) -> None:
        self._cfg = config
        self._state = GazeState.NEUTRAL
        self._candidate: Optional[GazeState] = None
        self._candidate_since: float = 0.0  # host_time of first crossing
        self._return_since: Optional[float] = None

    # ------------------------------------------------------------------
    @property
    def config(self) -> Optional[ClassifierConfig]:
        return self._cfg

    @config.setter
    def config(self, cfg: ClassifierConfig) -> None:
        self._cfg = cfg
        self.reset()

    def reset(self) -> None:
        self._state = GazeState.NEUTRAL
        self._candidate = None
        self._candidate_since = 0.0
        self._return_since = None

    @property
    def state(self) -> GazeState:
        return self._state

    # ------------------------------------------------------------------
    def update(self, deviation: float, host_time: float) -> ClassificationResult:
        """Feed one deviation sample and return the (possibly new) state."""
        if self._cfg is None:
            return ClassificationResult(self._state, deviation, False)

        prev_state = self._state

        # Decide which directional region the sample is in.
        in_left  = self._past_threshold(deviation, self._cfg.left_threshold)
        in_right = self._past_threshold(deviation, self._cfg.right_threshold)
        in_dead  = abs(deviation) < self._cfg.return_threshold

        if self._state == GazeState.NEUTRAL:
            target = None
            if in_left:  target = GazeState.LEFT
            if in_right: target = GazeState.RIGHT
            if target is None:
                self._candidate = None
            else:
                if self._candidate != target:
                    self._candidate = target
                    self._candidate_since = host_time
                elif host_time - self._candidate_since >= self._cfg.enter_dwell_s:
                    self._state = target
                    self._candidate = None
                    self._return_since = None
        else:
            # Currently committed to LEFT or RIGHT. Wait for the user to
            # come back inside the dead zone for a sustained interval.
            if in_dead:
                if self._return_since is None:
                    self._return_since = host_time
                elif host_time - self._return_since >= self._cfg.return_dwell_s:
                    self._state = GazeState.NEUTRAL
                    self._return_since = None
            else:
                self._return_since = None

        return ClassificationResult(
            state=self._state,
            deviation=deviation,
            state_changed=(self._state != prev_state),
        )

    # ------------------------------------------------------------------
    @staticmethod
    def _past_threshold(value: float, threshold: float) -> bool:
        """Sign-aware "is value past threshold in the threshold's direction"."""
        if threshold == 0.0:
            return False
        if threshold > 0.0:
            return value >= threshold
        return value <= threshold
