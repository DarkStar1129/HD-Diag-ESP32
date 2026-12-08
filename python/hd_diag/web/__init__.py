# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The firmware's web UI served from a computer (`hd-diag web`)."""
from .server import WebServer

__all__ = ["WebServer"]
