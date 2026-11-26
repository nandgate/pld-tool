#!/usr/bin/env python3
"""Gate for `jedwalk.py` — the software control that says whether a bitstream
computes its design at all. A tool that decides whether bench time was wasted
needs a gate.

`shared` is the subject because it is combinational and its cover goes through a
BURIED node.

The expectations here come from `pack`'s covers, NOT from the fuses: `jedwalk`
reads the bitstream with `verify.py`'s decode, so a truth table taken from the
same decode would agree with itself no matter how wrong both were. Two
independent routes from one netlist is the point.

Four mutations, each aimed at a way the walk could report a clean PASS while
being blind:

  1. a flipped bit in the truth table          -> must FAIL, on that row
  2. two `out` rows swapped in the `.pins`     -> must FAIL (a transposed column)
  3. one flipped fuse                          -> must FAIL, not crash
  4. a `clk` row                               -> must be REFUSED by name

Mutation 3 matters most: a walker that raises `KeyError` on a cover naming an
unpublished column aborts, and an aborted gate is a passing gate.

Run: ``python3 test/test_jedwalk.py``.
"""

import random
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import jedwalk                                            # noqa: E402
import jesd                                               # noqa: E402
from model import Device                                  # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402

D = ROOT / "designs" / "shared"
PINS, SOP = str(D / "shared.pins"), str(D / "shared.sop.json")
ROWS = 200

fails = []


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    if not cond:
        fails.append(msg)
    return bool(cond)


def eval_cover(cover, invert, values):
    """Evaluate one packed cover. Deliberately NOT verify.eval_cover -- this is
    the independent half of the comparison."""
    v = 0
    for term in cover:
        if all(values[s] == (1 if pol == "P" else 0) for s, pol in term):
            v = 1
            break
    return v ^ (1 if invert else 0)


def truth_from_pack(design, ins, outs, rows):
    """[(in_bits, out_bits)] computed from pack's covers, never from fuses."""
    table = []
    for bits in rows:
        values = {sig: b for (sig, _), b in zip(ins, bits)}
        for name, node in design["nodes"].items():
            values[name] = eval_cover(node["cover"], node["invert"], values)
        out = "".join(str(eval_cover(design["outputs"][s]["cover"],
                                     design["outputs"][s]["invert"], values))
                      for s, _ in outs)
        table.append(("".join(str(b) for b in bits), out))
    return table


def tmp(text, suffix):
    f = Path(tempfile.mkstemp(suffix=suffix)[1])
    f.write_text(text)
    return str(f)


def main():
    rnd = random.Random(20260830)
    dev = Device("ATF1504AS")
    design = pack(SOP, PINS)
    fuses = assemble_logic(dev, place_and_route(dev, design))

    rows = jedwalk.parse_pins(PINS)
    ins = [(s, p) for s, p, r in rows if r == "in"]
    outs = [(s, p) for s, p, r in rows if r == "out"]
    check(len(design["nodes"]) >= 1,
          f"subject goes through a buried node ({len(design['nodes'])})")

    sample = [[rnd.randint(0, 1) for _ in ins] for _ in range(ROWS)]
    truth = truth_from_pack(design, ins, outs, sample)
    check(any(o != "0" * len(outs) for _, o in truth),
          "the sampled rows are not all-zero -- an all-zero table guards nothing")

    print("A. the honest bitstream agrees with pack's covers")
    bad, *_ = jedwalk.walk(dev, fuses, ins, outs, truth)
    check(not bad, f"{len(truth)} rows, {len(bad)} disagree")

    print("B. mutation 1 -- one flipped bit in the truth table")
    hot = next(i for i, (_, o) in enumerate(truth) if "1" in o)
    mut = list(truth)
    row, out = mut[hot]
    j = out.index("1")
    mut[hot] = (row, out[:j] + "0" + out[j + 1:])
    bad, *_ = jedwalk.walk(dev, fuses, ins, outs, mut)
    check(len(bad) == 1 and bad[0][0] == row,
          f"caught, on that row alone ({len(bad)} rows)")

    print("C. mutation 2 -- two `out` rows swapped (a transposed column)")
    swapped = list(outs)
    swapped[0], swapped[1] = swapped[1], swapped[0]
    bad, *_ = jedwalk.walk(dev, fuses, ins, swapped, truth)
    check(len(bad) > 0, f"caught ({len(bad)} of {len(truth)} rows)")

    print("D. mutation 3 -- one flipped fuse, and it must REPORT, not raise")
    for i in range(len(fuses)):
        if fuses[i]:
            broken = list(fuses)
            broken[i] = 0
            try:
                bad, *_ = jedwalk.walk(dev, broken, ins, outs, truth)
            except Exception as e:                        # pragma: no cover
                check(False, f"fuse {i} raised {type(e).__name__}: {e}")
                break
            if bad:
                check(True, f"fuse {i} caught ({len(bad)} of {len(truth)} rows), "
                            f"no exception")
                break
    else:                                                  # pragma: no cover
        check(False, "no single fuse flip changed the walk -- the subject is blind")

    print("E. a sequential design is REFUSED by name, not walked")
    pins_txt = Path(PINS).read_text() + "\nclk  37   clk\n"
    argv = sys.argv
    sys.argv = ["jedwalk", tmp(pins_txt, ".pins"),
                tmp("".join(f"{i} {o}\n" for i, o in truth), ".truth"),
                "--jed", tmp("", ".jed")]
    try:
        jedwalk.main()
        check(False, "a clk row was accepted")
    except SystemExit as e:
        check(isinstance(e.code, str) and "clk" in e.code,
              f"refused by name: {str(e.code).splitlines()[0][:70]}")
    finally:
        sys.argv = argv

    print()
    if fails:
        print(f"FAIL - {len(fails)} check(s): " + "; ".join(fails))
        return 1
    print("PASS - jedwalk agrees with pack on an honest bitstream and catches "
          "all four mutations.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
