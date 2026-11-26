#!/usr/bin/env python3
"""Gate for `rtl_oracle` -- the RTL expectations the fitter's gates use.

A gate that passes its own mutation is wrong, so every path the oracle's users
rely on is broken here on purpose and must FAIL:

  A. an honest bitstream passes (invert, tri1, wide6);
  B. the RTL is changed (`&` -> `|`) and the same bitstream now disagrees;
  C. one crosspoint fuse is flipped and the walk disagrees;
  D. a tri-state output's enable is forced on and the hi-Z rows disagree;
  E. a cascade expander is cut off the chain (`cas_mux=GND`) and the walk
     disagrees -- a walker that read only the consumer's own terms would fail a
     correct `wide6`, so this path is guarded both ways;
  F. an output read back through another output's pad (`shared2`'s y4 reads
     y0's pin) follows a mutation of y0;
  H. `rtl_sequence` (the bench's stateful traces) reports a register as x
     before its first edge and as the RTL says after, including a mutation;
  G. the paths that THROW: an RTL output left at x, a missing Verilog file, and
     a clocked `.pins` row all raise instead of passing.

Needs z3 and iverilog (the container). Run: ``python3 test/test_rtl_oracle.py``.
"""

import random
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device, extract_field                   # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic, set_mc_field         # noqa: E402
from jedwalk import walk                                  # noqa: E402
from rtl_oracle import (rtl_truth, rtl_sequence,        # noqa: E402
                        walk_design, walk_rtl)

DESIGNS = ROOT / "designs"


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def build(dev, name):
    d = DESIGNS / name
    return assemble_logic(dev, place_and_route(
        dev, pack(str(d / f"{name}.sop.json"), str(d / f"{name}.pins"))))


def raises(fn):
    try:
        fn()
    except Exception as e:                                # noqa: BLE001
        return f"{type(e).__name__}: {str(e).splitlines()[0][:70]}"
    return None


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. honest bitstreams pass")
    fuses = {n: build(dev, n) for n in ("invert", "gate2", "tri1", "wide6")}
    for n in ("invert", "tri1", "wide6"):
        bad, rows = walk_design(dev, fuses[n], DESIGNS / n)
        ok &= check(not bad, f"{n}: {len(rows) - len(bad)}/{len(rows)} rows")

    print("B. the RTL changes, the bitstream does not -> disagreement")
    with tempfile.TemporaryDirectory() as td:
        v = Path(td) / "gate2.v"
        v.write_text((DESIGNS / "gate2" / "gate2.v").read_text().replace("a & b", "a | b"))
        bad, _ = walk_rtl(dev, fuses["gate2"], v, "gate2", [("a", 2), ("b", 3)], [("y", 44)])
    ok &= check(len(bad) == 2, f"gate2 against `a | b`: {len(bad)} rows disagree (expect 2)")

    print("C. one crosspoint fuse flipped -> disagreement")
    m = dev._d["macrocells"]["MC11"]
    a, b = m["pterm_ranges"]["PT1"]
    col = fuses["invert"][a:b].index(0)                   # the one connected literal
    broken = list(fuses["invert"])
    broken[a + col] = 1
    bad, _ = walk_design(dev, broken, DESIGNS / "invert")
    ok &= check(bool(bad), f"invert with its literal disconnected: {len(bad)} rows disagree")

    print("D. a tri-state output's enable forced on -> the hi-Z rows disagree")
    broken = list(fuses["tri1"])
    a, b = dev._d["macrocells"]["MC11"]["pterm_ranges"]["PT5"]
    broken[a:b] = [1] * (b - a)                           # erased PT5 = always enabled
    bad, rows = walk_design(dev, broken, DESIGNS / "tri1")
    z_rows = sum("z" in e for _, e in rows)
    ok &= check(len(bad) == z_rows and z_rows > 0,
                f"tri1 with OE forced on: {len(bad)} rows disagree, the {z_rows} hi-Z rows")

    print("E. a cascade expander cut off the chain -> disagreement")
    broken = list(fuses["wide6"])
    set_mc_field(broken, dev, "MC10", "cas_mux", "GND")
    bad, rows = walk_design(dev, broken, DESIGNS / "wide6")
    ok &= check(bool(bad), f"wide6 without its expander: {len(bad)}/{len(rows)} rows disagree")

    print("F. an output read through another output's pad follows it")
    d = DESIGNS / "shared2"
    s2 = build(dev, "shared2")
    ins = [(f"i{k}", p) for k, p in enumerate((2, 3, 5, 6, 8, 10, 11, 12, 13, 14,
                                               15, 18, 19, 20, 21, 22))]
    ins += [("s0", 23), ("s1", 25), ("s2", 27), ("s3", 28)]
    outs = [(f"y{k}", p) for k, p in enumerate((30, 31, 33, 34, 35, 42, 43, 44))]
    truth = rtl_truth(d / "shared2.v", "shared2", [s for s, _ in ins], [s for s, _ in outs])
    sample = random.Random(34).sample(truth, 4000)
    ok &= check(not walk(dev, s2, ins, outs, sample)[0], "honest shared2: 4000 sampled rows agree")
    broken = list(s2)
    xf = dev._d["macrocells"]["MC52"]["xor_invert"]       # y0, on pin 30
    now = dev.value_name(xf, extract_field(s2, xf))
    set_mc_field(broken, dev, "MC52", "xor_invert", "on" if now == "off" else "off")
    bad = walk(dev, broken, ins, outs, sample)[0]
    y4_wrong = sum(e[4] != g[4] for _, e, g in bad if len(g) == 8)
    ok &= check(y4_wrong > 0, f"y0 inverted: y4, which reads y0's pad, is wrong on {y4_wrong} rows")

    print("G. the paths that throw, throw")
    with tempfile.TemporaryDirectory() as td:
        v = Path(td) / "xout.v"
        v.write_text("module xout(input a, output y); assign y = 1'bx; endmodule\n")
        e = raises(lambda: rtl_truth(v, "xout", ["a"], ["y"]))
        ok &= check(e is not None, f"an x output raises ({e})")
        e = raises(lambda: rtl_truth(Path(td) / "missing.v", "missing", ["a"], ["y"]))
        ok &= check(e is not None, f"a missing Verilog file raises ({e})")
    e = raises(lambda: walk_design(dev, fuses["invert"], DESIGNS / "dff1"))
    ok &= check(e is not None, f"a clocked design is refused ({e})")

    print("H. rtl_sequence: x before the first edge, the RTL after it")
    dff1 = DESIGNS / "dff1" / "dff1.v"
    rows = ["00", "10", "01", "11", "00", "10"]       # clk,d: edges at rows 1, 3, 5
    got = rtl_sequence(dff1, "dff1", ["clk", "d"], ["q"], rows)
    ok &= check(got == ["x", "0", "0", "1", "1", "0"], f"dff1 trace {got}")
    with tempfile.TemporaryDirectory() as td:
        v = Path(td) / "dff1.v"
        v.write_text(dff1.read_text().replace("posedge clk", "negedge clk"))
        mut = rtl_sequence(v, "dff1", ["clk", "d"], ["q"], rows)
    ok &= check(mut != got, f"clocked on the other edge, the trace changes {mut}")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
