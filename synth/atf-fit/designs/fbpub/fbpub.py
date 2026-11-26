#!/usr/bin/env python3
"""Build the foldback-publisher fixture: design -> .jed (+ a functional check).

A small bitstream that exercises the dual-publish foldback (``pt1_mux=flb``) and
nothing else, so a bench failure implicates the foldback and nothing more.

The cover is specified here rather than synthesised from ``fbpub.v``: the RTL flow
does not publish for a design this small (see ``fbpub.v``'s header). What is under test is the FUSE RECIPE — PT1 steered to
the block-local FLB column, the literal negation that makes the column read as an
OR, a reader consuming it as one literal, and the host cell's own cover surviving
its shift onto PT2.

    python3 designs/fbpub/fbpub.py                 # build + check
    python3 designs/fbpub/fbpub.py -o out.jed      # somewhere else

Exit status is nonzero if the assembled fuses do not compute the intended
function, so this doubles as a gate. It is NOT proof: the check shares
``verify``'s model of the fabric with the assembler. Only the part settles it.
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
#
# ALL THREE OUTPUTS MUST SHARE ONE BLOCK. The `MC<n>_FLB` column is block-local,
# so a publisher can only feed readers in its own block. Block B's usable I/O
# is {8, 10, 11, 12, 13, 14, 15}; 13/14/15 are contiguous on the board.
PINS = {"a": 40, "b": 39, "c": 38, "d": 35}
OUT_PINS = {"y1": 13, "y2": 15, "y3": 14}

# The publisher's PT1 carries the cube (a & b), so the column its readers see is
# the COMPLEMENT: ~(a & b) = ~a | ~b. Two literals for one product term.
DESIGN = {
    "inputs": {sig: {"pin": pin} for sig, pin in PINS.items()},
    "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]}},
    "outputs": {
        # Two independent readers, so a single broken reader is distinguishable
        # from a broken column.
        "y1": {"pin": OUT_PINS["y1"], "cover": [[("F", "P"), ("c", "P")]]},
        "y2": {"pin": OUT_PINS["y2"], "cover": [[("F", "P"), ("d", "P")]]},
        # The host: a 2-term cover against a capacity of 5, so it has a spare PT1
        # for the publisher to ride on. Its function is just `c` — deliberately
        # simple, because its job here is to prove that hosting did not corrupt it.
        "y3": {"pin": OUT_PINS["y3"], "cover": [[("c", "P"), ("d", "P")],
                                                [("c", "P"), ("d", "N")]]},
    },
}

# Intended functions, written independently of the covers above (this is the same
# statement as fbpub.v). F = ~(a&b).
WANT = {
    "y1": lambda a, b, c, d: (1 - (a & b)) & c,
    "y2": lambda a, b, c, d: (1 - (a & b)) & d,
    "y3": lambda a, b, c, d: c,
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
                    default=Path(__file__).resolve().parent / "build" / "fbpub.jed")
    ap.add_argument("--device", default="ATF1504AS")
    args = ap.parse_args(argv)

    dev = Device(args.device)
    logic = solver.place_and_route(dev, DESIGN)
    fuses = assemble.assemble_logic(dev, logic)

    fb_mc = logic["foldbacks"]["F"]["mc"]
    hosts = [o for o, s in logic["outputs"].items() if s["mc"] == fb_mc]
    ok = True

    print(f"publisher F on {fb_mc}"
          + (f", SHARING it with output {hosts[0]}" if hosts
             else " on a DEDICATED macrocell (no host had a spare PT1)"))
    if field(dev, fuses, fb_mc, "pt1_mux") != "flb":
        print(f"  [XX] {fb_mc}.pt1_mux is not 'flb' — nothing is published"); ok = False
    else:
        print(f"  [OK] {fb_mc}.pt1_mux = flb")

    for o, spec in logic["outputs"].items():
        print(f"  {o}: pin {DESIGN['outputs'][o]['pin']} -> {spec['mc']}")

    bad = []
    for combo in product((0, 1), repeat=4):
        inputs = dict(zip("abcd", combo))
        for o in DESIGN["outputs"]:
            got = evaluate(dev, fuses, logic["outputs"][o]["mc"], inputs)
            if got != WANT[o](*combo):
                bad.append(f"{o}(a={combo[0]},b={combo[1]},c={combo[2]},"
                           f"d={combo[3]})={got} want {WANT[o](*combo)}")
    if bad:
        print(f"  [XX] {len(bad)} truth-table mismatches: {bad[:4]}"); ok = False
    else:
        print("  [OK] all 3 outputs match the intended function over all 16 inputs")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(jesd.write_jed(
        fuses, design_spec="atf-fit fbpub", device=args.device).encode("latin-1"))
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
