# EOG Cursor — first working software stack

A complete, runnable software stack for controlling a desktop cursor with
horizontal electrooculography. Built for a final-year Biomedical Engineering
project that uses a custom analogue front-end and a Teensy 4.0.

This is **version 1**: single horizontal channel, left/right cursor motion,
calibration workflow, real-time plotting, CSV logging, dark Qt GUI. The
architecture is deliberately modular so a vertical channel, blink detection
and HID mouse mode can be added later without rewriting anything.

---

## 1. Architecture overview

```
   ┌──────────────┐  USB CDC   ┌─────────────────────────────────────────┐
   │ Teensy 4.0   │  CSV       │  Desktop application (Python / PySide6) │
   │ firmware     │ ─────────► │                                         │
   │ (eog_fw)     │            │  SerialWorker  ──►  SignalProcessor     │
   └──────────────┘            │       │                  │              │
                               │       │                  ▼              │
                               │       │            Calibration          │
                               │       │                  │              │
                               │       │                  ▼              │
                               │       │             Classifier          │
                               │       │                  │              │
                               │       │       ┌──────────┴──────────┐   │
                               │       │       ▼                     ▼   │
                               │       │  CursorController      LivePlot │
                               │       │       │                     │   │
                               │       └───────┴────► CsvLogger ◄────┘   │
                               │                                         │
                               │                  Main window (Qt)       │
                               └─────────────────────────────────────────┘
```

**Data flow**

1. The Teensy ADC samples the analogue front-end output at 500 Hz.
2. The firmware streams each sample as one CSV line over USB serial:
   `D,<idx>,<raw>,<mv>\n`.
3. `SerialWorker` runs in its own QThread, reads complete lines, parses
   them, and emits `Sample` objects via Qt signals.
4. `SignalProcessor` applies a 50 Hz notch and a 10 Hz Butterworth low-pass,
   tracks the slowly drifting baseline with an exponential moving average
   (with a deadband so sustained gazes are not tracked out as drift), and
   emits a `ProcessedSample` containing the deviation = filtered − baseline.
5. `Calibration` collects deviation samples during three timed phases and
   computes per-direction entry thresholds plus a return threshold.
6. `Classifier` is a three-state hysteretic state machine
   (`NEUTRAL`/`LEFT`/`RIGHT`) with dwell-time gating that prevents blinks
   and noise spikes from causing false triggers.
7. `CursorController` translates the current state into continuous cursor
   motion with adjustable speed and an emergency stop. Driven from a
   60 Hz Qt timer.
8. `LivePlot` is two stacked pyqtgraph plots: filtered + baseline on top,
   deviation with threshold lines on the bottom.
9. `CsvLogger` writes every processed sample to a timestamped CSV when
   logging is enabled.

---

## 2. Folder structure

```
eog_cursor/
├── README.md
├── firmware/
│   └── eog_firmware.ino          # Teensy 4.0 firmware (Arduino IDE)
└── desktop/
    ├── main.py                   # entry point
    ├── requirements.txt
    └── eog/
        ├── __init__.py
        ├── serial_worker.py      # serial acquisition thread
        ├── signal_processor.py   # filters + baseline tracker
        ├── calibration.py        # 3-phase calibration state machine
        ├── classifier.py         # NEUTRAL/LEFT/RIGHT classifier
        ├── cursor_controller.py  # pyautogui-based cursor mover
        ├── logger.py             # CSV logger
        └── gui/
            ├── __init__.py
            ├── main_window.py    # composes everything
            ├── plot_widget.py    # live scrolling plot
            └── style.py          # dark stylesheet
```

---

## 3. Installation

### 3.1 Firmware (Teensy 4.0)

1. Install Arduino IDE 2.x.
2. Install Teensyduino (PJRC) following their instructions for your OS.
3. Open `firmware/eog_firmware.ino` in Arduino IDE.
4. Tools → Board → "Teensy 4.0". Tools → USB Type → "Serial".
   Tools → CPU Speed → "600 MHz" (default is fine).
5. Click Upload.

After upload, open Tools → Serial Monitor at 115200 baud and you should
see one info line: `I,EOG-FW v1.0 ready`. Type `START` to begin streaming;
you should see lines starting with `D,`.

### 3.2 Desktop application

Tested with Python 3.10 and 3.11.

```bash
cd desktop
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows:
.venv\Scripts\activate

pip install -r requirements.txt
```

**Linux notes**: pyautogui needs `python3-tk` and either X11 or XWayland.
On Wayland-only sessions cursor control may not work; the app will still
run, plot data and log CSVs, but the cursor checkbox will be disabled.

**macOS notes**: pyautogui needs Accessibility permission. System Settings
→ Privacy & Security → Accessibility → add your terminal application.

**Windows notes**: nothing extra. The Teensy enumerates as a COM port.

---

## 4. Running

```bash
cd desktop
python main.py
```

1. Plug the Teensy in.
2. Click **Refresh** in the Connection panel and pick the Teensy port.
3. Click **Connect**. The status dot turns green and streaming starts
   automatically. You should see live signal in both plots.
4. With the electrodes on and in place (or with a 1 mV bench signal
   injected), click **Start calibration**. Follow the on-screen prompts:
   look straight, then left, then right, 5 seconds each.
5. If calibration succeeds, the threshold lines appear in the deviation
   plot and the **Enable cursor movement** checkbox unlocks.
6. Click **Save samples to CSV** if you want a recording (file goes to
   `desktop/logs/eog_session_YYYYMMDD_HHMMSS.csv`).
7. Tick **Enable cursor movement** when you are ready. The cursor will
   start drifting left or right whenever the classifier reports LEFT or
   RIGHT. Adjust the speed slider to taste.
8. The big red **EMERGENCY STOP** button immediately disables cursor
   movement. Moving the real mouse to a screen corner also trips
   pyautogui's failsafe and stops motion.

---

## 5. How calibration works

Calibration is three timed phases of 5 seconds each (15 s total).

| Phase    | What you do                                  | What we measure          |
|----------|----------------------------------------------|--------------------------|
| NEUTRAL  | Look straight ahead at a fixed target        | mean and std of deviation |
| LEFT     | Hold gaze far left                           | median deviation         |
| RIGHT    | Hold gaze far right                          | median deviation         |

From these we compute:

* `left_threshold  = 0.40 × left_peak_median`   (signed)
* `right_threshold = 0.40 × right_peak_median`  (signed)
* `return_threshold = 0.20 × min(|left_threshold|, |right_threshold|)`

The 0.40 / 0.20 entry/return fractions are deliberately conservative.
A value past 40 % of the calibrated peak is "definitely" gazing in that
direction; a value below 20 % of the smaller threshold is "definitely"
back at neutral. The gap between these two is the hysteresis band.

A calibration is rejected as invalid if:

* either held-gaze peak is smaller than `max(3 × σ_neutral, 5 mV)`
  (held gaze is buried in noise), or
* both peaks have the same sign (electrodes might be mis-wired or both
  are picking up the same artefact).

To tune sensitivity later, edit the constructor defaults in
`eog/calibration.py` (`entry_fraction` and `return_fraction`).

---

## 6. How cursor control logic works

Two layers:

**Classifier** (in `classifier.py`)

A small state machine with dwell timing:

* From `NEUTRAL`, if the deviation passes the left or right entry
  threshold and stays past it for `enter_dwell_s` seconds (default 80 ms),
  transition to `LEFT` or `RIGHT`.
* From `LEFT`/`RIGHT`, if the deviation comes back inside the dead zone
  (`|deviation| < return_threshold`) and stays there for `return_dwell_s`
  seconds (default 150 ms), transition back to `NEUTRAL`.

The dwell timers are the main defence against blinks (typical blink
artefact is < 50 ms in the deviation signal after low-pass filtering)
and isolated noise spikes.

**Cursor controller** (in `cursor_controller.py`)

While the classifier reports `LEFT` or `RIGHT`, a 60 Hz timer calls
`pyautogui.moveRel(dx, 0)` with `dx = speed_px_per_s × dt`. This produces
smooth continuous drift in the chosen direction. The vertical cursor
position is left alone.

Why drift mode and not absolute mapping? Absolute gaze-to-position
mapping would require multi-point calibration and a much higher quality
signal. Continuous-drift cursor control is the standard first-prototype
approach for assistive EOG and is what we want for v1.

Tuning:

* `speed_px_per_s` — slider in the GUI. Default 350.
* `enter_dwell_s` / `return_dwell_s` — `classifier.py`. Increase if
  you get false triggers, decrease if the cursor feels sluggish.
* `entry_fraction` / `return_fraction` — `calibration.py`. Increase
  `entry_fraction` if false triggers persist; decrease if the cursor
  ignores genuine left/right gazes.

---

## 7. Testing with live hardware

**Stage A — bench test before electrodes**

1. Connect the Teensy. Open the desktop app and connect.
2. Verify the filtered plot shows a flat trace around 1500–1700 mV with
   noise on the order of a few millivolts. If it is stuck at 0 or 3300,
   the analogue front-end output is railed — go back to multimeter
   testing.
3. Inject a 1 mV p-p, 2 Hz sine wave at the input through your 1000:1
   attenuator (see the prototype guide). The deviation plot should show
   a clean 2 Hz sine of around ±100 mV.
4. Click **Start calibration**. Use the function generator to swing the
   signal in one direction during the LEFT phase and the other direction
   during the RIGHT phase. The calibration should succeed and the
   classifier should respond when you reproduce those swings.

**Stage B — electrodes on a person**

Only do this with supervisor approval and laptop on battery.

1. Apply Ambu electrodes per the prototype guide (E1 left canthus,
   E2 right canthus, REF forehead).
2. Wait at least 5 minutes for the electrode-skin interface to settle.
   Watch the baseline in the top plot stop drifting.
3. Tick **Save samples to CSV** before starting calibration so you have
   a record.
4. Run calibration. Look straight ahead, then far left, then far right.
5. Try a few left/right gazes after calibration completes. Verify the
   state label changes correctly.
6. Only after the classifier behaves correctly, tick **Enable cursor
   movement**. Start the speed slider low (say 150 px/s).

**Stage C — fault diagnosis**

| Symptom                                       | Likely cause                                       |
|-----------------------------------------------|----------------------------------------------------|
| No data, only `I,` and `S,` lines             | Stream not started — click Connect again or send `START` from Serial Monitor |
| Plot shows flat line at 0 or 3300 mV          | Analogue front-end railed — see prototype testing  |
| Deviation never moves during gaze             | Electrodes loose, gel dried out, or wrong polarity |
| Calibration fails: "buried in noise"          | Signal is too small. Check gain, electrode contact |
| Calibration fails: "same sign"                | Both electrodes seeing the same signal — wiring fault or REF in wrong place |
| State label flickers between LEFT and RIGHT   | Reduce speed, increase enter_dwell, or recalibrate |
| Cursor moves the wrong way                    | Tick **Invert horizontal**                         |

---

## 8. How to add a second EOG channel later

The architecture has hooks for this. You will need to change three things:

1. **Firmware** — set `kNumChannels = 2` and modify the data record to
   include both channels: `D,<idx>,<raw_h>,<mv_h>,<raw_v>,<mv_v>\n`. The
   ADC reads remain identical, just on a second pin (e.g. A1).
2. **SerialWorker** — extend the `Sample` dataclass with the vertical
   field and update `_handle_data` to parse 4 numbers instead of 2.
3. **SignalProcessor** — instantiate two independent processors, one per
   channel (no other changes — the class is stateless across instances).
4. **Classifier** — replace the 3-state machine with a 5-state one
   (`NEUTRAL`/`LEFT`/`RIGHT`/`UP`/`DOWN`) that runs the same hysteresis
   logic on each axis independently.
5. **CursorController** — call `moveRel(dx, dy)` with both deltas.

**Blink click**: Vertical channel exhibits a sharp narrow positive
spike during a blink (eyelid sweep). After adding the vertical channel,
add a `BlinkDetector` that thresholds the vertical channel's high-pass
component (HP at 1 Hz) and emits a `click` event when a spike of
> ~150 mV lasting < 200 ms is observed. Then `pyautogui.click()`.

**HID mouse mode**: Replace the USB type from `Serial` to `Serial+Mouse`
in the Teensy IDE menu, and have the firmware itself emit `Mouse.move()`
calls based on a packet from the host telling it the desired velocity.
This removes the host-side jitter of pyautogui and makes the device
work without the desktop app for live demos.

---

## 9. Future extensions

* **Vertical channel and blink click** as above.
* **Adaptive thresholds** that update slowly during use, so a long
  session does not need recalibration.
* **HID mouse mode** for true plug-and-play operation.
* **Replay mode** in the desktop app — load a CSV file and play it back
  through the same processor/classifier so you can iterate on the
  algorithm without the user being present.
* **Confusion matrix evaluation** — log ground-truth events (a metronome
  cue: "look left", "look right") alongside classifier output to compute
  precision/recall as quantitative dissertation evidence.

---

## 10. Known limitations

* Single horizontal channel only.
* Cursor moves continuously while in LEFT/RIGHT state — there is no
  velocity ramp-down.
* No on-screen target / dwell-click for absolute selection.
* The notch filter is fixed at 50 Hz. If you take this to a 60 Hz mains
  region, edit `notch_freq_hz` in `MainWindow.__init__`.
* CSV logging is uncompressed; ~50 MB per hour at 500 Hz.
