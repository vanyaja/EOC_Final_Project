"""Cursor controller.

Translates GazeState into cursor motion. The actual mouse movement is done
through pyautogui, which is the most portable cross-platform option for a
student project (Windows / macOS / Linux all supported with one library).

Safety
------
* enabled flag - cursor control is OFF by default and must be explicitly
  toggled on by the user. Stops accidental movement during testing.
* emergency_stop() - immediate hard stop. Sets enabled=False and recentres
  state. Bound to a button in the GUI and ideally to a hotkey.
* pyautogui.FAILSAFE = True - moving the real mouse to a screen corner
  will raise an exception, so the user can always regain control.

Movement model
--------------
While the classifier reports LEFT or RIGHT, the cursor moves at a constant
horizontal velocity (px/s). The vertical position is left alone. We do not
implement absolute gaze-to-position mapping in v1 because it requires
multi-point calibration and a much higher-quality signal; continuous-drift
mode is the standard first-prototype approach for assistive EOG.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from .classifier import GazeState

try:
    import pyautogui
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.0
    _PYAUTOGUI_OK = True
except Exception as _exc:
    pyautogui = None  # type: ignore
    _PYAUTOGUI_OK = False
    _PYAUTOGUI_ERR = str(_exc)


@dataclass
class CursorConfig:
    speed_px_per_s: float = 350.0
    invert_horizontal: bool = False  # if True, swap left/right output


class CursorController:
    def __init__(self, config: Optional[CursorConfig] = None) -> None:
        self._cfg = config or CursorConfig()
        self._enabled = False
        self._last_tick: Optional[float] = None
        self._current_state: GazeState = GazeState.NEUTRAL

    # ------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def available(self) -> bool:
        return _PYAUTOGUI_OK

    @property
    def unavailable_reason(self) -> str:
        if _PYAUTOGUI_OK:
            return ""
        return _PYAUTOGUI_ERR

    @property
    def config(self) -> CursorConfig:
        return self._cfg

    def set_speed(self, px_per_s: float) -> None:
        self._cfg.speed_px_per_s = max(0.0, float(px_per_s))

    def set_invert(self, invert: bool) -> None:
        self._cfg.invert_horizontal = bool(invert)

    def enable(self) -> bool:
        if not _PYAUTOGUI_OK:
            return False
        self._enabled = True
        self._last_tick = None
        return True

    def disable(self) -> None:
        self._enabled = False
        self._last_tick = None

    def emergency_stop(self) -> None:
        self.disable()
        self._current_state = GazeState.NEUTRAL

    # ------------------------------------------------------------------
    def update_state(self, state: GazeState) -> None:
        self._current_state = state
        if state == GazeState.NEUTRAL:
            self._last_tick = None  # reset dt accumulator on each rest

    def tick(self) -> None:
        """Call this from a periodic timer (e.g. 60 Hz) to apply motion."""
        if not self._enabled or not _PYAUTOGUI_OK:
            return
        if self._current_state == GazeState.NEUTRAL:
            self._last_tick = None
            return

        now = time.monotonic()
        if self._last_tick is None:
            self._last_tick = now
            return
        dt = now - self._last_tick
        self._last_tick = now

        dx = self._cfg.speed_px_per_s * dt
        if self._current_state == GazeState.LEFT:
            dx = -dx
        if self._cfg.invert_horizontal:
            dx = -dx

        try:
            # moveRel is non-blocking; we move the cursor relative to its
            # current position so we don't fight other applications.
            pyautogui.moveRel(int(round(dx)), 0, duration=0)
        except Exception:
            # If pyautogui's failsafe trips (cursor in screen corner), stop.
            self.emergency_stop()
