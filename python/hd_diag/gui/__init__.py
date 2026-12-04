# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Desktop GUI (PySide6). Start it with `hd-diag-gui` or `python -m hd_diag.gui`.
Needs the optional GUI dependency: pip install -e "python[gui]"."""
from __future__ import annotations

import sys


def create_app(argv: list[str] | None = None):
    """Create the QApplication with the dark orange theme (separate from main() so tests can use it)."""
    from PySide6.QtWidgets import QApplication

    from .theme import STYLESHEET
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("HD Diag ESP32")
    app.setOrganizationName("HD-Diag-ESP32")
    app.setStyle("Fusion")                       # same look on Windows, macOS and Linux
    app.setStyleSheet(STYLESHEET)
    return app


def main() -> int:
    try:
        import PySide6  # noqa: F401
    except ImportError:
        print('The GUI needs PySide6: pip install -e "python[gui]"', file=sys.stderr)
        return 1
    app = create_app()
    from .main_window import MainWindow
    window = MainWindow()
    window.show()
    return app.exec()
