#!/usr/bin/env python3
"""Walk a `.jed` against the RTL's truth table -- the SOFTWARE control for a
bench result. Host-side, standard library plus this repo; no hardware.

    python3 synth/atf-fit/jedwalk.py <top>.pins build/<top>.truth \
        --jed build/<top>.atf-fit.jed

A bench number is only as good as the assumption that the bitstream computes
the design. So: **walk a bitstream against the RTL before believing a single
bench number from it**, and diff it against the file you think it varies before
spending bench time.

What it does: decodes the fuses with `verify.py`'s primitives -- `foldback_terms`
/ `foldback_value` for published columns, `output_function` / `eval_cover` for
each macrocell -- and evaluates every row of `build/<top>.truth`. It shares
nothing with `pack.py`, so a packer defect cannot hide from it.

Column order comes from `<top>.pins`, the same convention `logicic.py` uses:
`in` rows in file order name the input columns, `out` rows in file order name
the output columns. No pin number and no signal name is restated here.

Combinational designs only. `clk`, `clr` and `io` rows are refused by name --
a truth table cannot express a clock edge or a released pad, which is the same
line `logicic.py` draws.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atf15xx"))

import jesd                                                  # noqa: E402
from model import Device                                     # noqa: E402
from verify import (output_function, eval_cover,              # noqa: E402
                    foldback_terms, foldback_value, output_enable)
from logicic import parse_pins, load_truth                    # noqa: E402

# How many times to re-evaluate the buried/published nodes before reading the
# outputs. Feedback is combinational here, so a fixed point exists; iterating
# past it is free and iterating short of it would silently read a stale node.
SETTLE_PASSES = 8


def macrocell_of_pin(dev, tqfp):
    """TQFP pin number -> the macrocell whose pad it is."""
    pad = {int(p): m for m, p in dev.pinmap.items()}.get(tqfp)
    if pad is None:
        raise SystemExit(f"jedwalk: TQFP {tqfp} is not a bonded I/O on "
                         f"{dev.name}/{dev.package}")
    for mc, rec in dev._d["macrocells"].items():
        if rec.get("pad") == pad:
            return mc
    raise SystemExit(f"jedwalk: no macrocell owns pad {pad} (TQFP {tqfp})")


def walk(dev, fuses, ins, outs, truth):
    """Evaluate every truth row out of the fuses. Returns the disagreements."""
    blocks = {m: b for b, r in dev._d["blocks"].items() for m in r["macrocells"]}
    src = {sig: f"{ {int(p): m for m, p in dev.pinmap.items()}[pin] }_PAD"
           for sig, pin in ins}
    reader = {sig: macrocell_of_pin(dev, pin) for sig, pin in outs}

    # Every cell any reader depends on, found by following the covers rather
    # than listed -- a design that gains a second buried node needs no edit
    # here. Two kinds: a buried cell read through its feedback (`MC<n>_FB`), and
    # an OUTPUT read back through its own pad (`M<n>_PAD` that is not an input):
    # yosys merges identical outputs, so `shared2` drives y4 from y0's pin.
    # The search is transitive, so a node that reads another node is found too.
    pad_owner = {r["pad"]: mc for mc, r in dev._d["macrocells"].items()
                 if r.get("pad")}
    inputs = set(src.values())

    def decoded(mc):
        try:
            return output_function(dev, fuses, mc)
        except KeyError:
            return None                  # drives nothing; reported per row
    func, frontier = {}, list(reader.values())
    fed = {}                             # source name -> the cell that drives it
    while frontier:
        mc = frontier.pop()
        if mc in func:
            continue
        func[mc] = decoded(mc)
        for term in (func[mc] or (None,))[0] or []:
            for s, _ in ([] if term == "VCC" else term):
                if s.endswith("_FB"):
                    fed[s] = s[:-3]
                elif s.endswith("_PAD") and s not in inputs and s[:-4] in pad_owner:
                    fed[s] = pad_owner[s[:-4]]
                else:
                    continue
                frontier.append(fed[s])
    buried = sorted({m for s, m in fed.items() if s.endswith("_FB")})
    columns = foldback_terms(dev, fuses)
    enable = {sig: output_enable(dev, fuses, reader[sig]) for sig, _ in outs}
    pad_enable = {s: output_enable(dev, fuses, m) for s, m in fed.items()
                  if s.endswith("_PAD")}

    def function_of(mc):
        if func[mc] is None:
            raise KeyError(f"{mc}_FB")
        return func[mc]

    bad = []
    for row, exp in truth:
        v = {src[sig]: int(b) for (sig, _), b in zip(ins, row)}
        # A cover can name a source the bitstream never drives -- a published
        # column that was not published, a feedback from an unused cell. That
        # is a DEFECT in the bitstream, not a crash in the walker, so it is
        # reported as a disagreement. Letting the KeyError escape would abort
        # the run, and an aborted gate is a passing gate.
        # Seed every internal node so the first pass can read one that is
        # evaluated later in the same pass; the passes then settle it. A true
        # missing source still raises, because it is never seeded.
        for name in list(fed) + list(columns):
            v[name] = 0
        try:
            for _ in range(SETTLE_PASSES):
                for name, term in columns.items():
                    v[name] = foldback_value(term, v)
                for name, mc in fed.items():
                    oe = pad_enable.get(name, "VCC")
                    if oe != "VCC" and (oe == "GND" or not eval_cover([oe], False, v)):
                        # A pad read back while its own driver is off is
                        # floating: nothing in the fuses says what it reads.
                        raise KeyError(f"{name} (driver off)")
                    terms, inv, xt = function_of(mc)
                    v[name] = eval_cover(terms, inv, v, xt)
            got = ""
            for sig, _ in outs:
                # A pad whose driver is off reads as `z`, which is what the
                # RTL's `1'bz` writes into the truth table.
                oe = enable[sig]
                if oe == "GND" or (oe != "VCC" and not eval_cover([oe], False, v)):
                    got += "z"
                    continue
                terms, inv, xt = function_of(reader[sig])
                got += str(eval_cover(terms, inv, v, xt))
        except KeyError as e:
            got = f"<undriven source {e.args[0]}>"
        if got != exp:
            bad.append((row, exp, got))
    return bad, reader, buried, columns, blocks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pins", help="<top>.pins -- names the truth table columns")
    ap.add_argument("truth", help="build/<top>.truth, written by `make sim`")
    ap.add_argument("--jed", required=True, help="the bitstream to walk")
    ap.add_argument("--device", default="ATF1504AS")
    ap.add_argument("--package", default="TQFP44")
    a = ap.parse_args()

    dev = Device(a.device, package=a.package)
    rows = parse_pins(a.pins)
    for sig, _, role in rows:
        if role not in ("in", "out"):
            raise SystemExit(
                f"jedwalk: {sig} is `{role}` -- only `in` and `out` can appear "
                f"in a truth table. A clock edge, a global clear and a released "
                f"pad have no column; use verify.simulate for sequential designs.")
    if any(pin is None for _, pin, _ in rows):
        raise SystemExit("jedwalk: an `auto` row has no pin, so the fuses "
                         "cannot be tied to a column. Place every signal.")
    ins = [(s, p) for s, p, r in rows if r == "in"]
    outs = [(s, p) for s, p, r in rows if r == "out"]

    truth = load_truth(a.truth)
    n_in, n_out = len(truth[0][0]), len(truth[0][1])
    if (n_in, n_out) != (len(ins), len(outs)):
        raise SystemExit(
            f"jedwalk: {a.truth} has {n_in} input and {n_out} output columns, "
            f"but {a.pins} declares {len(ins)} `in` and {len(outs)} `out` rows.")

    fuses = jesd.read_jed(Path(a.jed).read_bytes())[0]
    bad, reader, buried, columns, blocks = walk(dev, fuses, ins, outs, truth)

    print(f"jed    : {a.jed}")
    print(f"truth  : {a.truth} ({len(truth)} rows, from the RTL)")
    print("inputs : " + "  ".join(f"{s}/p{p}" for s, p in ins))
    print("readers: " + "  ".join(f"{s}/p{p}->{reader[s]}/blk{blocks[reader[s]]}"
                                  for s, p in outs))
    print(f"buried : {[(b, blocks[b]) for b in buried]}   "
          f"published columns: {list(columns)}")
    print()
    if not bad:
        print(f"PASS - the fuses compute the RTL on all {len(truth)} rows.")
        return 0
    print(f"FAIL - {len(bad)} of {len(truth)} rows disagree with the RTL. "
          f"Any bench number from this bitstream measures ITS defect, not the part.")
    for row, exp, got in bad[:16]:
        print(f"   in={row}  exp={exp}  got={got}")
    if len(bad) > 16:
        print(f"   ... and {len(bad) - 16} more")
    return 1


if __name__ == "__main__":
    sys.exit(main())
