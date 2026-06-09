"""Dark stylesheet for the EOG cursor application.

A flat, modern dark UI suitable for a project viva. Avoids gradients and
fancy effects, focuses on legibility and professional appearance.
"""

DARK_STYLESHEET = """
* {
    font-family: "Segoe UI", "SF Pro Text", "Helvetica Neue", Arial, sans-serif;
    font-size: 13px;
    color: #e6e6e6;
}

QMainWindow, QWidget {
    background-color: #1c1f24;
}

QGroupBox {
    background-color: #23272e;
    border: 1px solid #2e333b;
    border-radius: 8px;
    margin-top: 14px;
    padding: 12px 12px 12px 12px;
    font-weight: 500;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    color: #b8c0cc;
    font-weight: 600;
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}

QLabel { color: #d0d4dc; }
QLabel[role="muted"] { color: #7a818c; }
QLabel[role="value"] {
    color: #ffffff;
    font-size: 16px;
    font-weight: 500;
}

QPushButton {
    background-color: #2e333b;
    border: 1px solid #3a4049;
    border-radius: 6px;
    padding: 7px 14px;
    color: #e6e6e6;
}
QPushButton:hover  { background-color: #353b44; border-color: #4a5260; }
QPushButton:pressed{ background-color: #262a31; }
QPushButton:disabled {
    background-color: #23272e;
    color: #5a606a;
    border-color: #2a2f36;
}
QPushButton[role="primary"] {
    background-color: #2d6cdf;
    border-color: #2d6cdf;
    color: #ffffff;
    font-weight: 500;
}
QPushButton[role="primary"]:hover  { background-color: #3a78ea; }
QPushButton[role="primary"]:pressed{ background-color: #2660c8; }
QPushButton[role="danger"] {
    background-color: #c0392b;
    border-color: #c0392b;
    color: #ffffff;
    font-weight: 500;
}
QPushButton[role="danger"]:hover { background-color: #d44535; }

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
    background-color: #15181d;
    border: 1px solid #2e333b;
    border-radius: 5px;
    padding: 5px 8px;
    color: #e6e6e6;
    selection-background-color: #2d6cdf;
}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover { border-color: #3e4550; }
QComboBox QAbstractItemView {
    background-color: #1c1f24;
    border: 1px solid #2e333b;
    selection-background-color: #2d6cdf;
}

QCheckBox { spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px;
    border: 1px solid #3a4049;
    border-radius: 3px;
    background: #15181d;
}
QCheckBox::indicator:checked {
    background: #2d6cdf;
    border-color: #2d6cdf;
}

QSlider::groove:horizontal {
    height: 4px;
    background: #2e333b;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #2d6cdf;
    width: 16px;
    height: 16px;
    margin: -7px 0;
    border-radius: 8px;
}

QStatusBar {
    background-color: #15181d;
    color: #98a0ad;
    border-top: 1px solid #2e333b;
}
QStatusBar::item { border: none; }

QFrame#statusPill {
    background-color: #23272e;
    border-radius: 14px;
    padding: 4px 12px;
}

QLabel#stateNeutral { color: #98a0ad; font-weight: 600; font-size: 22px; }
QLabel#stateLeft    { color: #4dabf7; font-weight: 700; font-size: 22px; }
QLabel#stateRight   { color: #ff8a4d; font-weight: 700; font-size: 22px; }

QLabel#connDot { font-size: 18px; }
"""
