#!/usr/bin/env python3
"""Multiple global clocks in one fit.

`twoclk`: two registered outputs on two DIFFERENT clk-role pins (37 and 35). The
ATF1504AS has three low-skew global clock nets (GCLK1/2/3) sourced from pins
37/40/35 (``assemble.CLOCK_PIN_TO_GCLK``); each registered macrocell selects its
own via ``gclk_mux``, so distinct clock pins land on distinct GCLK nets with no
special handling (`tests/spichip` uses all three: CLK, WRn, RDn).

Note: the cycle simulator clocks every flop each step (one implicit clock), so it
cannot model independent clock DOMAINS — this test is therefore structural (each
output's macrocell selects the GCLK of its own clk pin). Run: ``python3
test/test_twoclk.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device, extract_field                   # noqa: E402
from pack import pack                                      # noqa: E402
from solver import place_and_route                         # noqa: E402
from assemble import assemble_logic, CLOCK_PIN_TO_GCLK     # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    d = ROOT / "designs" / "twoclk"
    ok = True

    design = pack(str(d / "twoclk.sop.json"), str(d / "twoclk.pins"))
    placement = place_and_route(dev, design)
    fuses = assemble_logic(dev, placement)

    def gclk_of(sig):
        mc = placement["outputs"][sig]["mc"]
        fld = dev._d["macrocells"][mc]["gclk_mux"]
        return dev.value_name(fld, extract_field(fuses, fld))

    print("each output selects the GCLK net of its own clk pin")
    ok &= check(gclk_of("qa") == CLOCK_PIN_TO_GCLK[37],
                f"qa (clk pin 37) -> {gclk_of('qa')} (expect {CLOCK_PIN_TO_GCLK[37]})")
    ok &= check(gclk_of("qb") == CLOCK_PIN_TO_GCLK[35],
                f"qb (clk pin 35) -> {gclk_of('qb')} (expect {CLOCK_PIN_TO_GCLK[35]})")
    ok &= check(gclk_of("qa") != gclk_of("qb"),
                "the two clocks route to DISTINCT global nets")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
