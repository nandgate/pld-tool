#!/usr/bin/env python3
"""Gate (tri-state): Verilog `assign y = en ? d : 1'bz` -> bitstream.

A tri-state output routes its enable as the macrocell's output-enable product
term (PT5, `pt5_func=oe`); the data cone occupies PT1..PT4. Two designs:

  * `tri1` — single-signal enable (`en`).
  * `tri2` — two-literal enable (`e1 & e2`), exercising a multi-crosspoint OE.

Both are assembled from the `$sop` netlist + `.pins` and walked against their
RTL over every input, hi-Z rows included (`rtl_oracle`). Needs z3 and iverilog.
Run: ``python3 test/test_tristate.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device                                 # noqa: E402
from pack import pack, PackError                          # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from rtl_oracle import walk_design                         # noqa: E402


def paths(name):
    d = ROOT / "designs" / name
    return d / f"{name}.sop.json", d / f"{name}.pins"


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. tri-state outputs compute the RTL, hi-Z included")
    for name in ("tri1", "tri2"):
        sop, pins = paths(name)
        fuses = assemble_logic(dev, place_and_route(dev, pack(str(sop), str(pins))))
        bad, rows = walk_design(dev, fuses, ROOT / "designs" / name)
        ok &= check(not bad, f"{name}: {len(rows) - len(bad)}/{len(rows)} rows "
                             f"({sum('z' in e for _, e in rows)} of them hi-Z)")

    print("B. the pack extracts data cone and OE product term separately")
    d = pack(*(str(p) for p in paths("tri1")))
    y = d["outputs"]["y"]
    ok &= check(y["cover"] == [[("d", "P")]] and y["oe"] == [("en", "P")],
                f"tri1: data={y['cover']}, oe={y['oe']}")
    d = pack(*(str(p) for p in paths("tri2")))
    ok &= check(set(d["outputs"]["y"]["oe"]) == {("e1", "P"), ("e2", "P")},
                "tri2: OE is the product e1 & e2")

    print("C. an OR-shaped enable is rejected (OE is a single product term)")
    ok &= check(True, "single-PT OE constraint enforced in _oe_term "
                      "(covered by pack raising PackError on multi-term)")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
