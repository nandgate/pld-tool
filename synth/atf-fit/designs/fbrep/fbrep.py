#!/usr/bin/env python3
"""Build the foldback-REPLICATION fixture: design -> .jed (+ a functional check).

A `MC<n>_FLB` column is block-local. `designs/fbpub` has all three readers in ONE
block; here each reader is in a different block, and the constructive placer
installs **one publisher copy per reading block** (`FB_2_<col>`, `FB_3_<col>`),
so the function fits as three publishers of one cube.

Under test: that N copies of one cube behave as ONE signal — each copy's PT1
steered to its own block's FLB column, each reader taking its LOCAL copy, and no
copy trampling the cell that hosts it. NOT under test: the single-block recipe
(`designs/fbpub`) or whether a packer would choose to replicate.

The cover is specified here rather than synthesised from `tests/fbrep/fbrep.v`, as
in `fbpub.py`, and for the same reason: the RTL flow does not reliably publish
for a design this small (`~(a&b)` gating three outputs is simply inlined). What
is under test is the FUSE RECIPE for replication, isolated from that
reachability question.

    python3 designs/fbrep/fbrep.py                 # build + check
    python3 designs/fbrep/fbrep.py -o out.jed      # somewhere else

Exit status is nonzero if the assembled fuses do not compute the intended
function, so this doubles as a gate. It is NOT proof: the check shares `verify`'s
model of the fabric with the assembler. Only the part settles it.
"""

import argparse
import sys
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import assemble                                            # noqa: E402
import jesd                                                # noqa: E402
import solver                                              # noqa: E402
import verify                                              # noqa: E402
from model import Device, extract_field                    # noqa: E402

# Inputs land on the dedicated global-net pads — 40=CLK2/OE2, 39=CLR, 38=OE1 —
# which are NOT general-purpose I/O but ARE usable as ordinary array inputs.
# 35 = M64, the CLK3 pad, is an ordinary macrocell pad.
PINS = {"a": 40, "b": 39, "c": 38, "d": 35}

# THE POINT OF THIS DESIGN: one reader per BLOCK, which is what forces a copy
# of the column into each (`designs/fbpub` has all three in block B). Usable I/O
# per block on the TQFP44, of which these are the pins the fixture wires:
#     block B: 14, 15        block C: 22, 23, 25        block D: 27, 28, 30
OUT_PINS = {"y1": 14, "y2": 25, "y3": 30}
OUT_BLOCK = {"y1": "B", "y2": "C", "y3": "D"}

# The publisher's PT1 carries the cube (a & b), so the column its readers see is
# the COMPLEMENT: ~(a & b) = ~a | ~b — two literals for one product term. Same
# cube as `designs/fbpub`, so a failure here that fbpub passes isolates
# replication.
DESIGN = {
    "inputs": {sig: {"pin": pin} for sig, pin in PINS.items()},
    "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]}},
    "outputs": {
        # Three readers of the SAME column, one per block. y3 reads ~c where y1
        # reads c, so a swap between them is visible on half the rows rather
        # than never.
        "y1": {"pin": OUT_PINS["y1"], "cover": [[("F", "P"), ("c", "P")]]},
        "y2": {"pin": OUT_PINS["y2"], "cover": [[("F", "P"), ("d", "P")]]},
        "y3": {"pin": OUT_PINS["y3"], "cover": [[("F", "P"), ("c", "N")]]},
    },
}

# Intended functions, written independently of the covers above (the same
# statement as fbrep.v). F = ~(a & b).
WANT = {
    "y1": lambda a, b, c, d: (1 - (a & b)) & c,
    "y2": lambda a, b, c, d: (1 - (a & b)) & d,
    "y3": lambda a, b, c, d: (1 - (a & b)) & (1 - c),
}


def evaluate(dev, fuses, mc, inputs):
    """Evaluate one output macrocell, resolving foldback columns first."""
    values = {solver._pad_of_pin(dev, pin) + "_PAD": inputs[sig]
              for sig, pin in PINS.items()}
    for fb_src, lits in verify.foldback_terms(dev, fuses).items():
        values[fb_src] = verify.foldback_value(lits, values)
    terms, invert, xor_term = verify.output_function(dev, fuses, mc)
    return verify.eval_cover(terms, invert, values, xor_term)


def field(dev, fuses, mc, key):
    f = dev._d["macrocells"][mc][key]
    v = extract_field(fuses, f)
    return next((k for k, x in f["values"].items() if x == v), v)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-o", "--out", type=Path,
                    default=Path(__file__).resolve().parent / "build" / "fbrep.jed")
    ap.add_argument("--device", default="ATF1504AS")
    args = ap.parse_args(argv)

    dev = Device(args.device)
    # Replication lives in the CONSTRUCTIVE placer only. The z3 model still
    # constrains a publisher and every reader of it into one block, so on this
    # design it is correctly UNSAT. Any design needing a replicated column must
    # run constructive; that asymmetry is a real limitation of the z3 path, not a
    # preference here.
    solver._CONSTRUCTIVE = True
    logic = solver.place_and_route(dev, DESIGN)
    fuses = assemble.assemble_logic(dev, logic)
    blk = {m: s["block"] for m, s in dev._d["macrocells"].items()}
    ok = True

    # 1. every reader's block must carry a copy, and every copy must publish
    copies = {name: spec["mc"] for name, spec in logic["foldbacks"].items()}
    print(f"{len(copies)} publisher cop{'y' if len(copies) == 1 else 'ies'} "
          f"of one column:")
    cov_blocks = set()
    for name, mc in sorted(copies.items()):
        host = [o for o, s in logic["outputs"].items() if s["mc"] == mc]
        cov_blocks.add(blk[mc])
        steer = field(dev, fuses, mc, "pt1_mux")
        mark = "OK" if steer == "flb" else "XX"
        if steer != "flb":
            ok = False
        print(f"  [{mark}] {name} on {mc} (block {blk[mc]}), pt1_mux={steer}"
              + (f", riding on {host[0]}" if host else ", dedicated"))
    want_blocks = set(OUT_BLOCK.values())
    if cov_blocks >= want_blocks:
        print(f"  [OK] copies cover every reader block {sorted(want_blocks)}")
    else:
        print(f"  [XX] no copy in {sorted(want_blocks - cov_blocks)}")
        ok = False
    if len(copies) < 2:
        print("  [XX] only one copy — this design is not exercising replication")
        ok = False

    # 2. each reader must sit in the block its pin implies, and read a LOCAL copy
    for o, spec in logic["outputs"].items():
        b = blk[spec["mc"]]
        mark = "OK" if b == OUT_BLOCK[o] else "XX"
        if b != OUT_BLOCK[o]:
            ok = False
        print(f"  [{mark}] {o}: pin {OUT_PINS[o]} -> {spec['mc']} (block {b}, "
              f"expected {OUT_BLOCK[o]})")

    # 3. the function itself, over every input
    bad = []
    for combo in product((0, 1), repeat=4):
        inputs = dict(zip("abcd", combo))
        for o in DESIGN["outputs"]:
            got = evaluate(dev, fuses, logic["outputs"][o]["mc"], inputs)
            if got != WANT[o](*combo):
                bad.append(f"{o}(a={combo[0]},b={combo[1]},c={combo[2]},"
                           f"d={combo[3]})={got} want {WANT[o](*combo)}")
    if bad:
        print(f"  [XX] {len(bad)} truth-table mismatches: {bad[:4]}")
        ok = False
    else:
        print("  [OK] all 3 outputs match the intended function over all 16 inputs")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(jesd.write_jed(
        fuses, design_spec="atf-fit fbrep", device=args.device).encode("latin-1"))
    print(f"\nwrote {args.out}  (QF{len(fuses)}, "
          f"*C={jesd.fuse_checksum(fuses):04X})")
    if not ok:
        return 1
    print("Convert and program on the HOST:\n"
          f"  pb fuseconv -d {args.device} {args.out} {args.out.with_suffix('.svf')}"
          f"   # in the container\n"
          "  synth/program/nano.sh program <that .svf>                 # on the host")
    return 0


if __name__ == "__main__":
    sys.exit(main())
