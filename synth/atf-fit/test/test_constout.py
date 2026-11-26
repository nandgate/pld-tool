#!/usr/bin/env python3
"""Gate: an output tied to a constant.

`designs/constout`:  y = a & b;  z = 1'b0;  w = 1'b1;

Yosys gives a constant-tied port no driver and no net at all -- the port's bit
list carries the literal STRING "0" or "1". Looked up as a net, that reads

    PackError: output net 0 has no driver (unconnected?)

for a design that is perfectly legal. A spare strobe held low, an unused pin tied
off, and a bus bit that folds to a constant all land there.

The macrocell realizes it with NO product terms: the sum of an empty cover is 0,
and the XOR invert makes it 1. Checked here at three levels, because each is
capable of being right while the next is wrong:

  A. `pack` -- both front ends. The SOP path and the word path reach it by
     different routes.
  B. the BITSTREAM, decoded from its own fuses. `pack` believing in an empty
     cover is worth nothing if `assemble` writes product terms that are not
     empty.
  C. the refusals: `x` and `z` constants, and a constant on a bidirectional pad,
     are refused BY NAME rather than guessed at.

B shares the fuse model with the assembler, so it cannot catch a shared wrong
belief -- that is what a run on the part is for (`tests/constout`, `make test`).

Run: ``python3 test/test_constout.py``.
"""

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import jesd                                               # noqa: E402
import verify                                             # noqa: E402
from model import Device                                  # noqa: E402
from pack import pack, PackError                          # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402

D = ROOT / "designs" / "constout"
PINS = str(D / "constout.pins")
SOP, WORDS = str(D / "constout.sop.json"), str(D / "constout.words.json")

fails = []


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    if not cond:
        fails.append(msg)
    return bool(cond)


def mc_of(dev, pin):
    pad = next(p for p, n in dev.pinmap.items() if int(n) == pin)
    return next(m for m, r in dev._d["macrocells"].items() if r.get("pad") == pad)


def variant(bits_for_z=None, direction_for_z=None):
    """A copy of the SOP netlist with port `z` altered, as a temp file."""
    d = json.loads(Path(SOP).read_text())
    z = d["modules"]["constout"]["ports"]["z"]
    if bits_for_z is not None:
        z["bits"] = bits_for_z
    if direction_for_z is not None:
        z["direction"] = direction_for_z
    f = Path(tempfile.mkstemp(suffix=".json")[1])
    f.write_text(json.dumps(d))
    return str(f)


def main():
    dev = Device("ATF1504AS")

    print("A. pack: a constant output is an EMPTY cover, inverted for 1")
    for label, net in (("sop ", SOP), ("word", WORDS)):
        design = pack(net, PINS)
        o = design["outputs"]
        check(set(o) == {"y", "z", "w"}, f"{label}: all three pins placed ({sorted(o)})")
        if set(o) != {"y", "z", "w"}:
            continue
        check(o["z"]["cover"] == [] and o["z"]["invert"] is False,
              f"{label}: z is 0 -- no product terms, not inverted")
        check(o["w"]["cover"] == [] and o["w"]["invert"] is True,
              f"{label}: w is 1 -- no product terms, inverted")
        check(len(o["y"]["cover"]) == 1 and len(o["y"]["cover"][0]) == 2,
              f"{label}: y still costs its one 2-literal term")
        check(o["z"]["pin"] == 43 and o["w"]["pin"] == 42 and o["y"]["pin"] == 44,
              f"{label}: pins come from .pins")

    print("B. the BITSTREAM drives the constants (decoded from its own fuses)")
    fuses = assemble_logic(dev, place_and_route(dev, pack(SOP, PINS)))
    for name, pin, want in (("z", 43, 0), ("w", 42, 1)):
        terms, invert, xor_term = verify.output_function(dev, fuses, mc_of(dev, pin))
        got = verify.eval_cover(terms, invert, {}, xor_term)
        check(terms == [] and xor_term is None and got == want,
              f"pin {pin} ({name}) decodes to constant {got}, want {want} "
              f"(terms={terms}, invert={invert})")
    # The real output must still be right next to them -- a fix that flattened
    # everything to a constant would pass the two checks above.
    tt, inv, xt = verify.output_function(dev, fuses, mc_of(dev, 44))
    srcs = sorted({s for t in tt for s, _ in t})
    check(len(tt) == 1 and len(srcs) == 2 and inv is False,
          f"pin 44 (y) is still a & b: {tt}")

    print("C. what is refused, and by name")
    for bits, why in (( ["x"], "x"), (["z"], "z")):
        try:
            pack(variant(bits_for_z=bits), PINS)
            check(False, f"a constant {why!r} output is refused")
        except PackError as e:
            check("z" in str(e) and repr(why) in str(e),
                  f"constant {why!r} refused by name: {str(e).splitlines()[0]}")
    # An `inout` needs role `io` in the .pins or the pre-existing role check
    # fires first -- which would leave this branch untested while looking green.
    io_pins = Path(tempfile.mkstemp(suffix=".pins")[1])
    io_pins.write_text(Path(PINS).read_text().replace("z  43   out", "z  43   io"))
    try:
        pack(variant(direction_for_z="inout"), str(io_pins))
        check(False, "a constant on a bidirectional pad is refused")
    except PackError as e:
        check("no output enable" in str(e),
              f"constant inout refused: {str(e).splitlines()[0]}")

    print("PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
