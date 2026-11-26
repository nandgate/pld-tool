#!/usr/bin/env python3
"""Gate (special I/O pads): outputs on PD1/PD2/CLK3 pads.

The solver's drivable-pad set must offer the pins whose pads carry a special
function (PD1=pin5, PD2=pin19, CLK3=pin35) but are ordinary general-purpose I/O
when that function is off — a design (e.g. breakout_test) needs them. Two checks:

  * the drivable set includes pins 5/19/35 (and still excludes the four JTAG
    pins);
  * an inverter driven onto pin 5 (`invpd`) computes its RTL over every input
    (`rtl_oracle`) — placing on a special pad needs no extra config.

Needs iverilog (the container). Run: ``python3 test/test_specialpad.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device                                 # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route, _io_macrocells        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from rtl_oracle import walk_design                         # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. the drivable-pad set offers the I/O-capable special pins")
    pinmap = dev._d["pins"]["TQFP44"]
    drivable = {int(pinmap[pad]) for pad in _io_macrocells(dev).values()}
    ok &= check({5, 19, 35} <= drivable, "pins 5 (PD1), 19 (PD2), 35 (CLK3) drivable")
    ok &= check(drivable.isdisjoint({1, 7, 26, 32}),
                "JTAG pins 1/7/26/32 stay excluded (JTAG on)")
    # Pin 25 (MC46) used to be excluded here as a database-omission singleton;
    # its fields are reconstructed now — see test_mc46.py, which owns that check.

    print("B. an output on a special pad (pin 5) computes the RTL")
    d = ROOT / "designs" / "invpd"
    design = pack(str(d / "invpd.sop.json"), str(d / "invpd.pins"))
    fuses = assemble_logic(dev, place_and_route(dev, design))
    bad, rows = walk_design(dev, fuses, d)
    ok &= check(not bad, f"invpd: y=~a on pin 5, {len(rows) - len(bad)}/{len(rows)} "
                         f"rows (no special-pad config needed)")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
