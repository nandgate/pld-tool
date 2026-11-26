#!/usr/bin/env python3
"""Gate for the product-term capacity ladder — and for the blind spot that can
hide it.

A macrocell's sum does NOT get a flat five product terms. PT3/PT4/PT5 are SHARED
between the sum and the async-reset / clock-enable / output-enable functions:

    sum capacity = 2 + (pt3_mux==sum) + (pt4_mux==sum) + (pt5_mux==sum)

Hardcoding `pt3_mux=ar`/`pt4_mux=clk_ce`/`pt5_mux=as_oe` in the output config
would let only PT1+PT2 reach the sum while the solver budgets 5: any output with
>=3 PTs would be silently wrong on silicon, the third term driving the async
reset instead of ORing in. And a decoder that reads PT crosspoints WITHOUT
modelling the pt3/4/5 muxes decodes the mis-steered PT3 as a cover term the
silicon never ORs in, and reports a correct truth table.

Checks:
  * `pt4` (4 product terms) computes `pt4.v` on all 256 inputs, with PT3 and PT4
    both released into the sum;
  * `pt3` (3 product terms) computes `pt3.v` on all 64 inputs, PT3 released;
  * `maj3` sets `pt3_mux=sum` and computes majority;
  * **the blind spot is closed**: re-introducing the bug (parking PT3 back on
    `ar`) makes `verify` report a *wrong* truth table.

The walk is our own decoder; the part is what finally settles a >2-PT cone.
Needs z3 and iverilog (the container). Run: ``python3 test/test_ptcapacity.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device, extract_field                  # noqa: E402
from pack import pack                                    # noqa: E402
from solver import place_and_route                       # noqa: E402
from assemble import assemble_logic, set_mc_field        # noqa: E402
from verify import decode_cover, truth_table             # noqa: E402
from rtl_oracle import walk_design                       # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def fit(dev, name):
    d = ROOT / "designs" / name
    design = pack(str(d / f"{name}.sop.json"), str(d / f"{name}.pins"))
    return assemble_logic(dev, place_and_route(dev, design)), design


def muxes(dev, fuses, mc):
    mcd = dev._d["macrocells"][mc]
    return tuple(dev.value_name(mcd[f], extract_field(fuses, mcd[f]))
                 for f in ("pt3_mux", "pt4_mux", "pt5_mux"))


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. a 4-PT cone computes the RTL (PT3+PT4 released)")
    mine, design = fit(dev, "pt4")
    ok &= check(len(design["outputs"]["y"]["cover"]) == 4, "pack found 4 product terms")
    bad, rows = walk_design(dev, mine, ROOT / "designs" / "pt4")
    ok &= check(not bad, f"pt4: {len(rows) - len(bad)}/{len(rows)} rows")
    ok &= check(muxes(dev, mine, "MC11") == ("sum", "sum", "as_oe"),
                f"pt4 muxes = pt3:sum pt4:sum pt5:as_oe (got {muxes(dev, mine, 'MC11')})")

    print("B. a 3-PT cone computes the RTL (PT3 released)")
    mine, design = fit(dev, "pt3")
    ok &= check(len(design["outputs"]["y"]["cover"]) == 3, "pack found 3 product terms")
    bad, rows = walk_design(dev, mine, ROOT / "designs" / "pt3")
    ok &= check(not bad, f"pt3: {len(rows) - len(bad)}/{len(rows)} rows")
    ok &= check(muxes(dev, mine, "MC11") == ("sum", "clk_ce", "as_oe"),
                f"pt3 muxes = pt3:sum pt4:clk_ce pt5:as_oe (got {muxes(dev, mine, 'MC11')})")

    print("C. maj3 — the design the old bug actually broke")
    mine, _ = fit(dev, "maj3")
    ok &= check(muxes(dev, mine, "MC11")[0] == "sum",
                "maj3 releases PT3 into the sum (was 'ar' = the bug)")
    srcs = sorted({s for t in decode_cover(dev, mine)["MC11"] for s, _ in t})
    tt = truth_table(dev, mine, "MC11", srcs)
    ok &= check(all(v == (sum(k) >= 2) for k, v in tt.items()),
                "maj3 computes majority(a,b,c) on all 8 rows")

    print("D. the blind spot is closed — verify now SEES the old bug")
    # Re-introduce exactly the old defect on a correct bitstream: park PT3 back on
    # the async reset. The cover's third term then cannot reach the sum, so the
    # decoded function must change. Before verify modelled the muxes this mutation
    # was completely invisible and the truth table still "passed".
    broken = list(mine)
    set_mc_field(broken, dev, "MC11", "pt3_mux", "ar")
    ok &= check(len(decode_cover(dev, broken)["MC11"]) == 2,
                "with PT3 parked on 'ar', only 2 terms decode as summed")
    tt_broken = truth_table(dev, broken, "MC11", srcs)
    ok &= check(tt_broken != tt,
                "the mutated bitstream now yields a DIFFERENT truth table (bug detectable)")
    ok &= check(not all(v == (sum(k) >= 2) for k, v in tt_broken.items()),
                "...and it is no longer majority — verify would fail the design")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
