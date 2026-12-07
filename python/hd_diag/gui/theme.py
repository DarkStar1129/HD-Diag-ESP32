# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Dark theme: black and charcoal surfaces with a Harley-style orange accent."""
from __future__ import annotations

from pathlib import Path

_ASSETS = Path(__file__).resolve().parent / "assets"
_CHECK = (_ASSETS / "check.svg").as_posix()

BG = "#0E0E10"            # window background
SURFACE = "#17181C"       # cards, sidebar, tables
SURFACE_2 = "#1F2126"     # inputs, table header, hover
BORDER = "#2B2E35"
TEXT = "#ECECEE"
MUTED = "#9BA1AA"
ORANGE = "#FF6A13"
ORANGE_HOVER = "#FF8236"
ORANGE_PRESSED = "#D9550A"
GOOD = "#3FB950"
BAD = "#F2564B"
WARN = "#E3A008"

STYLESHEET = f"""
* {{ font-size: 10pt; }}
QMainWindow, QWidget#root {{ background: {BG}; color: {TEXT}; }}
QWidget {{ color: {TEXT}; }}
QLabel {{ background: transparent; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="h1"] {{ font-size: 17pt; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: 12pt; font-weight: 700; }}
QLabel[role="badge"] {{ color: {ORANGE}; border: 1px solid {ORANGE}; border-radius: 9px; padding: 1px 8px;
                        font-size: 8.5pt; font-weight: 700; }}

/* Top bar */
QFrame#topbar {{ background: {BG}; border-bottom: 2px solid {ORANGE}; }}
QLabel#brand {{ font-size: 15pt; font-weight: 800; }}
QLabel#status_pill {{ border-radius: 11px; padding: 3px 12px; font-weight: 700; }}
QLabel#status_pill[state="off"] {{ background: {SURFACE_2}; color: {MUTED}; }}
QLabel#status_pill[state="on"] {{ background: #13361F; color: {GOOD}; }}
QLabel#status_pill[state="busy"] {{ background: #3A2410; color: {ORANGE}; }}

/* Sidebar */
QListWidget#nav {{ background: {SURFACE}; border: none; border-right: 1px solid {BORDER}; outline: none;
                   padding-top: 8px; }}
QListWidget#nav::item {{ padding: 10px 16px; margin: 2px 8px; border-radius: 8px; color: {MUTED}; }}
QListWidget#nav::item:hover {{ background: {SURFACE_2}; color: {TEXT}; }}
QListWidget#nav::item:selected {{ background: {SURFACE_2}; color: {ORANGE}; border-left: 3px solid {ORANGE};
                                  font-weight: 700; }}

/* Cards */
QFrame[role="card"] {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame[role="notice"] {{ background: #24170D; border: 1px solid #6B3A12; border-radius: 10px; }}

/* Buttons */
QPushButton {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 16px;
               color: {TEXT}; }}
QPushButton:hover {{ border-color: {ORANGE}; }}
QPushButton:disabled {{ color: #5C6068; border-color: {BORDER}; background: {SURFACE}; }}
QPushButton[kind="primary"] {{ background: {ORANGE}; border: 1px solid {ORANGE}; color: #111; font-weight: 700; }}
QPushButton[kind="primary"]:hover {{ background: {ORANGE_HOVER}; }}
QPushButton[kind="primary"]:pressed {{ background: {ORANGE_PRESSED}; }}
QPushButton[kind="primary"]:disabled {{ background: #4A2A16; border-color: #4A2A16; color: #8A6A55; }}
QPushButton:checked {{ background: #3A2410; border-color: {ORANGE}; color: {ORANGE}; font-weight: 700; }}
QPushButton[kind="danger"] {{ border-color: #6E2A25; color: {BAD}; }}
QPushButton[kind="danger"]:hover {{ border-color: {BAD}; }}

/* Inputs */
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 10px;
                        selection-background-color: {ORANGE}; selection-color: #111; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ORANGE}; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; border: 1px solid {BORDER}; selection-background-color: {ORANGE};
                               selection-color: #111; outline: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {BORDER}; border-radius: 4px; background: {SURFACE_2}; }}
QCheckBox::indicator:checked {{ background: {ORANGE}; border-color: {ORANGE}; image: url("{_CHECK}"); }}

/* Tables */
QTableWidget {{ background: {SURFACE}; alternate-background-color: #1A1C20; border: 1px solid {BORDER};
                border-radius: 10px; gridline-color: transparent; selection-background-color: #3A2410;
                selection-color: {TEXT}; }}
QHeaderView::section {{ background: {SURFACE_2}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
                        padding: 7px 10px; font-weight: 700; }}
QTableCornerButton::section {{ background: {SURFACE_2}; border: none; }}

/* Log */
QPlainTextEdit#log {{ background: #0A0A0C; border: 1px solid {BORDER}; border-radius: 10px; color: {MUTED};
                      font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace; font-size: 9pt; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {ORANGE}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QStatusBar {{ background: {SURFACE}; color: {MUTED}; border-top: 1px solid {BORDER}; }}
QToolTip {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {ORANGE}; padding: 4px; }}
QMessageBox, QDialog {{ background: {SURFACE}; }}
QProgressBar {{ background: {SURFACE_2}; border: none; border-radius: 5px; max-height: 10px; }}
QProgressBar::chunk {{ background: {ORANGE}; border-radius: 5px; }}
"""
