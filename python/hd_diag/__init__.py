# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""HD-Diag-ESP32 for a laptop: Harley-Davidson UDS-over-CAN diagnostics in Python.

Layers (see python/README.md):
    hd_diag.transport  - how bytes reach the bike (python-can + ISO-TP; later the OBDLink/STN adapter)
    hd_diag.uds        - a small UDS client (sessions, tester present, response-pending, DID / DTC services)
    hd_diag.tables     - data generated from the firmware headers (modules, DTC database, ECU-info items)
    hd_diag.dtc        - DTC record decoding, same output as the firmware
    hd_diag.sim        - simulated modules on a virtual CAN bus, for development and tests without a bike
"""

__version__ = "0.1.0"
