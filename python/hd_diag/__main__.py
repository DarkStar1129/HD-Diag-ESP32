# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""`python -m hd_diag ...` - same as the `hd-diag` command. See hd_diag/cli.py."""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
