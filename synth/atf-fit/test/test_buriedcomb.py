#!/usr/bin/env python3
"""Gate: the **buried combinational node** config.

A buried comb node computes a sum-of-products, drives no package pin, and reaches
the array only through its ``MC<n>_FB`` feedback. It is how a shared sub-expression
is computed once and read by several cones — the thing that lets a fitter *share*
logic rather than duplicate it into every reader.

  * a hand-built 3-term node on MC13, read by one pinned output, computes its
    RTL over every input;
  * `shared2` (a wide `c` read by 8 consumers, all 28 general-purpose I/O
    occupied) end to end -- pack, place, assemble -- computes `shared2.v` over
    all 2**20 inputs, with its node buried wherever our placer puts it.

The config is `OUTPUT_COMB_CONFIG` minus `slew_rate` (the pad is unused) plus
`pt5_func=oe`, mirroring how BURIED_REGISTER_CONFIG relates to the registered
output.

Needs z3 and iverilog (the container). Run: ``python3 test/test_buriedcomb.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import tempfile                                          # noqa: E402

from model import Device, extract_field                  # noqa: E402
from pack import pack                                    # noqa: E402
from solver import place_and_route                       # noqa: E402
from assemble import assemble_logic                      # noqa: E402
from verify import decode_cover                          # noqa: E402
from rtl_oracle import walk_design, walk_rtl             # noqa: E402

# What the hand-built placement in B is meant to compute.
NODE_V = """module node(input a, input b, input d, output y);
    wire c = (a & b) | (~a & d) | (~b & ~d);
    assign y = c;
endmodule
"""


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    mcs = dev._d["macrocells"]
    ok = True

    def vfield(fuses, mc, key):
        fld = mcs[mc][key]
        return dev.value_name(fld, extract_field(fuses, fld))

    ok &= check(mcs["MC13"]["pad"] not in dev._d["pins"]["TQFP44"],
                "MC13's pad M13 is not bonded on TQFP44 -- it can drive no pin")

    print("B. a hand-built 3-term buried node computes its RTL")
    pl = {"inputs": {"a": "M5_PAD", "b": "M4_PAD", "d": "M3_PAD"},
          "feedbacks": {"c": "MC13_FB"},
          "nodes": {"c": {"mc": "MC13",
                          "pterms": {"PT1": [("a", "P"), ("b", "P")],
                                     "PT2": [("a", "N"), ("d", "P")],
                                     "PT3": [("b", "N"), ("d", "N")]},
                          "invert": False, "registered": None}},
          "outputs": {"y": {"mc": "MC11", "pterms": {"PT1": [("c", "P")]},
                            "invert": False, "registered": None, "oe": None}}}
    mine = assemble_logic(dev, pl)
    with tempfile.TemporaryDirectory() as td:
        v = Path(td) / "node.v"
        v.write_text(NODE_V)
        bad, rows = walk_rtl(dev, mine, v, "node",
                             [("a", 2), ("b", 3), ("d", 5)], [("y", 44)])
    ok &= check(not bad, f"MC13 node read by pin 44: {len(rows) - len(bad)}/{len(rows)} rows")
    ok &= check(vfield(mine, "MC13", "cas_mux") == "GND",
                "MC13 is not a cascade expander (cas_mux=GND) -- a real buried node")

    print("C. the node is wired as a node, not an output")
    ok &= check(vfield(mine, "MC13", "oe_mux") == "VCC_pt5",
                "oe_mux=VCC_pt5 — harmless, it 'enables' a no-connect pad")
    ok &= check(vfield(mine, "MC13", "slew_rate") == "slow",
                "slew_rate stays at the template default (no pad to drive)")
    ok &= check(vfield(mine, "MC13", "fb_mux") == "comb"
                and vfield(mine, "MC13", "o_mux") == "comb",
                "fb_mux/o_mux=comb — the sum reaches the array via MC13_FB")

    print("D. the node's cover round-trips, and its consumer reads the feedback")
    cover = decode_cover(dev, mine)
    ok &= check(len(cover["MC13"]) == 3, f"MC13 decodes to its 3 terms (got {len(cover['MC13'])})")
    ok &= check(cover["MC11"] == [[("MC13_FB", "P")]],
                f"the output reads MC13_FB as its single literal (got {cover['MC11']})")

    print("E. shared2 end to end: a node shared by 8 consumers, all I/O occupied")
    d = ROOT / "designs" / "shared2"
    design = pack(str(d / "shared2.sop.json"), str(d / "shared2.pins"))
    bad, rows = walk_design(dev, assemble_logic(dev, place_and_route(dev, design)), d)
    ok &= check(not bad, f"shared2: {len(rows) - len(bad)}/{len(rows)} rows")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
