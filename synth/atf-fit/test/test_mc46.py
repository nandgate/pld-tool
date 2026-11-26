#!/usr/bin/env python3
"""Gate: the reconstructed MC46 fields (pin 25) — the database-omission singleton.

prjbureau's `database.json` gives 63 of the ATF1504AS's 64 macrocells a 27-field
record; MC46 (pad M46 = pin 25) is missing `oe_mux`/`o_mux`/`d_mux`/`dfast_mux`.
That is an upstream omission, not silicon — pin 25 is ordinary general-purpose
I/O. `model._DB_PATCHES` supplies the four fields, reconstructed from block C's
regular fuse layout. Checks:

  * the patched record matches every other macrocell's field set, and the five
    reconstructed fuses are claimed by no other field (they were "unmodeled");
  * the fuse numbers interpolate block C's layout exactly (the reconstruction is
    a consequence of the pattern, not a guess fitted to one bitstream);
  * pin 25 is now drivable, completing all 28 TQFP44 general-purpose I/O;
  * `inv25` (y=~a forced onto pin 25) and `tri25` (a tri-state output there, how
    breakout_test drives it) compute their RTL over every input (`rtl_oracle`).

F and G cannot prove the reconstruction on their own: the walker reads MC46
through the same patched database the assembler writes it with. The proof is
`inv25` and `tri25` on the part (`fixture_bench.py`).

Needs iverilog (the container). Run: ``python3 test/test_mc46.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device, load_database                  # noqa: E402
from pack import pack                                    # noqa: E402
from solver import place_and_route, _io_macrocells       # noqa: E402
from assemble import assemble_logic                      # noqa: E402
from rtl_oracle import walk_design                       # noqa: E402

PATCHED = ("oe_mux", "o_mux", "d_mux", "dfast_mux")


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    mcs = dev._d["macrocells"]
    ok = True

    print("A. the vendored database is the one with the hole")
    raw = load_database()["ATF1504AS"]["macrocells"]
    missing = {n for n, mc in raw.items() if not all(f in mc for f in PATCHED)}
    ok &= check(missing == {"MC46"},
                f"MC46 alone lacks {'/'.join(PATCHED)} upstream (found {sorted(missing)})")

    print("B. the patched record is now shaped like every other macrocell")
    ok &= check(set(mcs["MC46"]) == set(mcs["MC45"]),
                "MC46's field set == MC45's (27 fields)")

    print("C. the reconstruction follows block C's layout")
    # Macrocells alternate ascending/descending within each pair, so MC46's
    # fuses are the ones the pattern skips between MC45 and MC47.
    ok &= check(mcs["MC46"]["d_mux"]["fuses"] == [32442],
                "d_mux = 32442 (between MC45's 32441 and MC47's 32445)")
    ok &= check(mcs["MC46"]["o_mux"]["fuses"] == [32452],
                "o_mux = 32452 (between MC47's 32451 and MC45's 32455)")
    ok &= check(mcs["MC46"]["oe_mux"]["fuses"] == [32602, 32603, 32613],
                "oe_mux = [32602,32603,32613] (MC45 [..600,601,614], MC47 [..604,605,610])")
    ok &= check(mcs["MC46"]["dfast_mux"]["fuses"] == mcs["MC46"]["o_mux"]["fuses"],
                "dfast_mux aliases o_mux, as on all 63 other macrocells")

    print("D. the reconstructed fuses were previously unowned")
    # Every fuse we claim must have sat in coverage()'s "unmodeled" bucket:
    # a collision would mean the reconstruction stole another field's bits.
    others = set()
    for label, field in dev.named_fields():
        if not label.startswith("mc.MC46."):
            others.update(field["fuses"])
    claimed = {f for name in PATCHED for f in mcs["MC46"][name]["fuses"]}
    ok &= check(claimed == {32442, 32452, 32602, 32603, 32613},
                "five distinct fuses claimed")
    ok &= check(claimed.isdisjoint(others),
                "none of them is named by any other field in the database")

    print("E. pin 25 is drivable — all 28 general-purpose I/O now available")
    pinmap = dev._d["pins"]["TQFP44"]
    drivable = {int(pinmap[pad]) for pad in _io_macrocells(dev).values()}
    ok &= check(25 in drivable, "pin 25 (MC46) is offered to the solver")
    ok &= check(len(drivable) == 28, f"28 drivable pads (got {len(drivable)})")
    ok &= check(drivable.isdisjoint({1, 7, 26, 32}),
                "the four JTAG pins stay excluded (JTAG on)")

    print("F/G. an output, and a tri-state output, on pin 25 compute the RTL")
    for name in ("inv25", "tri25"):
        d = ROOT / "designs" / name
        design = pack(str(d / f"{name}.sop.json"), str(d / f"{name}.pins"))
        fuses = assemble_logic(dev, place_and_route(dev, design))
        bad, rows = walk_design(dev, fuses, d)
        ok &= check(not bad, f"{name}: {len(rows) - len(bad)}/{len(rows)} rows")
        pt5 = mcs["MC46"]["pt5_func"]
        if name == "tri25":
            ok &= check(dev.value_name(pt5, sum(fuses[f] << i for i, f in
                                                enumerate(pt5["fuses"]))) == "oe",
                        "tri25 drives MC46's OE from PT5 (pt5_func=oe)")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
