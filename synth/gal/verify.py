#!/usr/bin/env python3
"""Functional verifier for GAL fuse maps.

Decodes a JEDEC fuse map back into a boolean function per output -- straight from
the device model, not the assembler's intent -- and checks functional
equivalence against either:

  --jed  REF.JED                  another fuse map (e.g. the GALasm oracle), or
  --json TOP.json --pins TOP.pins the RTL (front.py's SOP netlist), i.e. the loop check
                                  "does the fuse map implement the design?".

Equivalence is by exhaustive truth table over the union of referenced input pins
(PLD support sets are small); above a size cap it falls back to random sampling
with a warning. Closing this check covers the polarity-choice divergence (abc may
pick a cheaper but equivalent output polarity than the reference).

Combinational only. Pure Python, platform-neutral.
"""

import argparse
import itertools
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devices
import assemble


EXHAUSTIVE_CAP = 20  # <= this many support inputs -> full truth table

# The fuse-map -> {pin: (terms, active_high)} decode is device-specific and lives
# in the descriptor (dev.decode); everything below is device-agnostic.


def rtl_to_outputs(json_path, pins_path, top):
    """Build {output_pin: (terms, active_high)} from the SOP netlist + pin map."""
    pinmap = assemble.parse_pins(pins_path)
    mod = assemble.load_module(json_path, top)
    pinmap = assemble.bind_pins(pinmap, mod)
    sigs = assemble.extract_outputs(mod, pinmap)
    outs = {}
    for sig, o in sigs.items():
        # OE not modelled in the functional check: it compares the driven data
        # function (for a registered output, its D/next-state function, with the
        # fed-back Q pins as free variables). OE correctness is covered by the
        # bit-exact oracle diff.
        outs[pinmap[sig][0]] = (o.terms, not o.inverted)
    return outs


def eval_out(decoded, assign):
    terms, active_high = decoded
    s = False
    for lits in terms:
        t = True
        for pin, neg in lits:
            v = assign[pin]
            t = t and ((not v) if neg else v)
            if not t:
                break
        s = s or t
        if s:
            break
    return s if active_high else (not s)


def support_pins(*maps):
    pins = set()
    for m in maps:
        for v in m.values():
            if isinstance(v, str):
                continue
            for lits in v[0]:
                for pin, _ in lits:
                    pins.add(pin)
    return sorted(pins)


def compare(a, b, label_a, label_b):
    # outputs must be the same driven set
    keys_a, keys_b = set(a), set(b)
    ok = True
    if keys_a != keys_b:
        ok = False
        only_a = sorted(keys_a - keys_b)
        only_b = sorted(keys_b - keys_a)
        if only_a:
            print(f"  output pins only in {label_a}: {only_a}")
        if only_b:
            print(f"  output pins only in {label_b}: {only_b}")
    common = sorted(keys_a & keys_b)
    # out-of-scope (registered) outputs
    for pin in common:
        if isinstance(a[pin], str) or isinstance(b[pin], str):
            print(f"  pin {pin}: {a[pin] if isinstance(a[pin],str) else b[pin]} — skipped")
    common = [p for p in common if not isinstance(a[p], str) and not isinstance(b[p], str)]

    sup = support_pins({p: a[p] for p in common}, {p: b[p] for p in common})
    n = len(sup)
    if n <= EXHAUSTIVE_CAP:
        space = itertools.product((False, True), repeat=n)
        mode = f"exhaustive ({1 << n} rows over {n} inputs)"
        total = 1 << n
    else:
        space = (tuple(random.getrandbits(1) for _ in range(n)) for _ in range(200000))
        mode = f"RANDOM SAMPLE (200000 of 2^{n}) — support too large for exhaustive"
        total = 200000
    print(f"  inputs {sup}  ({mode})")

    mismatches = 0
    for combo in space:
        assign = dict(zip(sup, (bool(x) for x in combo)))
        for pin in common:
            if eval_out(a[pin], assign) != eval_out(b[pin], assign):
                mismatches += 1
                if mismatches <= 5:
                    invals = {f"pin{p}": int(assign[p]) for p in sup}
                    print(f"  MISMATCH pin {pin}: {label_a}={int(eval_out(a[pin],assign))} "
                          f"{label_b}={int(eval_out(b[pin],assign))} at {invals}")
    if mismatches or not ok:
        print(f"  FAIL: {mismatches} mismatching rows"
              + ("" if ok else " + output-set mismatch"))
        return False
    print(f"  PASS: {label_a} and {label_b} are functionally identical "
          f"({total} rows, {len(common)} outputs). ✓")
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jed", help="fuse map to verify (<top>.jed)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--jed", dest="ref_jed", metavar="REF.JED",
                   help="compare functionally against another fuse map")
    g.add_argument("--json", help="compare against RTL (needs --pins, --top)")
    ap.add_argument("--pins")
    ap.add_argument("--top")
    ap.add_argument("--device", default="ATF22V10C",
                    help="device fuse-map model to decode with (default: ATF22V10C)")
    a = ap.parse_args()

    dev = devices.get(a.device)
    def decode(path):
        try:
            return dev.decode(assemble.read_jed_fuses(path))
        except ValueError as e:                  # a fuse map that cannot work
            sys.exit(f"verify: {Path(path).name}: {e}")
    mine = decode(a.jed)
    if a.ref_jed:
        other = decode(a.ref_jed)
        la, lb = Path(a.jed).name, Path(a.ref_jed).name
    else:
        if not (a.json and a.pins and a.top):
            ap.error("--json mode needs --pins and --top")
        other = rtl_to_outputs(a.json, a.pins, a.top)
        la, lb = Path(a.jed).name, "RTL"

    print(f"verify: {la}  vs  {lb}")
    ok = compare(mine, other, la, lb)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
