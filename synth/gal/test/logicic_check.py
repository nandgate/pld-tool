#!/usr/bin/env python3
"""Regression gate for logicic.py — the vector generator.

NO THIRD PARTY. This checks the generator against the FUSE MAP it will actually
be run against, so it survives GALasm and the Atmel fitter being removed.

Why it exists: every silicon claim rests on logicic.py deciding what each pin
should read. If it is wrong, a good part gets reported broken (that happened:
cnt22, 27 false errors) or — worse — it emits vectors that check nothing, minipro
prints "successful", and a design looks proven when it was never tested.

Two independent things are compared:

  logicic.py   works out the expected pin levels by FORWARD-SIMULATING the RTL
               netlist, carrying register state vector to vector.
  this file    replays each vector LOCALLY against the decoded `.jed` — for every
               pin, the fuse rows say what that pin's function is, and the global
               AR/SP rows are read straight out of the fuse array. No forward
               simulation, no shared state model.

They start from different artifacts (netlist vs fuse map) and use different
methods, so a bug in either one shows up as a disagreement. That is the property
a shared-model check does NOT have — see the net_names self-loop bug, where
verify.py could not see the fault because it derived both sides the same way.

Also enforces NON-VACUITY: an output that is never actually asserted on is
reported. A test that checks nothing passes trivially, which is the failure mode
a green result cannot distinguish from success.

And UNUSED PINS: the generator expects every OLMC pin the design does not name
to float (Z). For every 16V8/20V8/22V10 design the silicon gate runs, this
checks that each such pin carries Z in every vector, and -- from the fuses, not
the generator -- that its cell can never drive it: a 22V10 cell's OE row is all
0; a 16V8/20V8 cell is AC1=1, with an all-0 OE row outside simple mode.

Run in the container (needs front.py -> Yosys):
    docker exec yosys-dev bash -lc \\
        'cd /share/synth/gal && python3 test/logicic_check.py'
"""

import subprocess
import sys
from pathlib import Path

GAL = Path(__file__).resolve().parent.parent
BUILD = GAL / "build"
sys.path.insert(0, str(GAL))
import assemble
import devices
import logicic
from devices import _galv8
sys.path.insert(0, str(GAL / "test"))
from silicon_gate import DESIGNS as SILICON_DESIGNS        # noqa: E402

BUILD.mkdir(exist_ok=True)
_results = []

# (top, source, pins, device, clock_walk)
DESIGNS = [
    ("hwtest",   "test/hwtest.v",   "test/hwtest.pins",   "GAL22V10", 0),
    ("decode2",  "test/decode2.v",  "test/decode2.pins",  "GAL22V10", 0),
    ("parity5",  "test/parity5.v",  "test/parity5.pins",  "GAL22V10", 0),
    ("probe22n", "test/probe22n.v", "test/probe22n.pins", "GAL22V10", 0),
    ("reg22",    "test/reg22.v",    "test/reg22.pins",    "GAL22V10", 4),
    ("arst",     "test/arst.v",     "test/arst.pins",     "GAL22V10", 4),
    ("aset",     "test/aset.v",     "test/aset.pins",     "GAL22V10", 4),
    ("sp",       "test/sp.v",       "test/sp.pins",       "GAL22V10", 4),
    ("cntr",     "test/cntr.v",     "test/cntr.pins",     "GAL22V10", 18),
    ("regio",    "test/regio.v",    "test/regio.pins",    "GAL22V10", 4),
    ("fbex22",   "test/fbex22.v",   "test/fbex22.pins",   "GAL22V10", 0),
]


def check(name, ok, detail=""):
    _results.append(ok)
    print(f"  {'PASS' if ok else 'FAIL'}: {name}")
    if detail and not ok:
        print("".join(f"      {ln}\n" for ln in detail.strip().splitlines()), end="")


def run(script, *args):
    p = subprocess.run([sys.executable, str(GAL / script), *map(str, args)],
                       capture_output=True, text=True, cwd=str(GAL))
    return p.returncode, p.stdout + p.stderr


# ---- the independent side: read everything out of the fuse array ------------

def control_term(dev, fuses, row):
    """A global control row (AR / SP) -> its product term, or None if it never
    fires. An untouched row is all-zeros, which decodes as a pin ANDed with its
    own complement -- i.e. constant false."""
    lits = dev._row_literals(dev._row(fuses, row))
    return None if lits is dev._CONST0 else lits


def term_true(term, vals):
    """Evaluate one product term over {pin: bool}; None if a literal is unknown."""
    unknown = False
    for pin, neg in term:
        v = vals.get(pin)
        if v is None:
            unknown = True                  # keep scanning: a false literal wins
        elif v == neg:
            return False
    return None if unknown else True


def sop_true(terms, vals):
    unknown = False
    for t in terms:
        r = term_true(t, vals)
        if r is None:
            unknown = True
        elif r:
            return True
    return None if unknown else False


def vector_pins(dev, toks):
    """A rendered vector -> {pin: bool} for every pin whose level is stated.
    Driven inputs and sensed outputs both give a level; X and Z do not."""
    vals = {}
    for i, t in enumerate(toks):
        if t in ("0", "1"):
            vals[i + 1] = t == "1"
        elif t in ("H", "L"):
            vals[i + 1] = t == "H"
    return vals


def replay(dev, fuses, vectors, clk_pin):
    """Check every vector against the decoded fuse map. Returns a list of
    complaints; empty means the generator and the fuse map agree."""
    dec = dev.decode(fuses)
    ar = control_term(dev, fuses, dev.AR_ROW)
    sp = control_term(dev, fuses, dev.SP_ROW)
    # A registered OLMC has ac1 == 0. Read that from the fuses, not from the RTL.
    reg = {dev.FIRST_OLMC_PIN + i for i in range(dev.NUM_OLMCS)
           if fuses[dev.CONFIG_BASE + 2 * dev.config_index(i) + 1] == 0}
    bad = []
    for k, toks in enumerate(vectors):
        cur = vector_pins(dev, toks)
        clocked = clk_pin is not None and toks[clk_pin - 1] == "C"
        # What a flop SEES at its edge. One vector sets its input levels and
        # pulses the clock on the same line, so the inputs sampled are THIS
        # vector's -- only the registered pins still carry the previous vector's
        # values, because those are the outputs about to change. Getting this
        # wrong makes every design whose D reads an input look broken.
        sample = None
        if k:
            prev = vector_pins(dev, vectors[k - 1])
            sample = dict(cur)
            for p in reg:
                if p in prev:
                    sample[p] = prev[p]
                else:
                    sample.pop(p, None)
        for pin, (terms, active_high) in dec.items():
            tok = toks[pin - 1]
            if tok not in ("H", "L"):
                continue                        # X / Z / driven -- nothing asserted
            want = tok == "H"
            if pin in reg:
                # A flop's rows decode to its NEXT-STATE function, evaluated on
                # what it samples at the edge (see `sample` above). AR is
                # asynchronous and judged on this vector's levels; SP needs the
                # edge, so it is judged on the sample.
                if ar is not None and term_true(ar, cur) is True:
                    got = not active_high        # flop cleared to 0
                elif not clocked or sample is None:
                    continue                     # holding, or no earlier state
                elif sp is not None and term_true(sp, sample) is True:
                    got = active_high            # flop set to 1 on the edge
                else:
                    s = sop_true(terms, sample)
                    if s is None:
                        continue
                    got = s if active_high else (not s)
            else:
                s = sop_true(terms, cur)
                if s is None:
                    continue
                got = s if active_high else (not s)
            if got != want:
                bad.append(f"vector {k:02d} pin {pin}: vectors say "
                           f"{'H' if want else 'L'}, fuse map says "
                           f"{'H' if got else 'L'}")
    return bad


def run_design(top, src, pins_path, device, walk):
    dev = devices.get(device)
    rc, out = run("front.py", "--top", top, src, "-o", "build")
    if rc != 0:
        check(f"[{top}] front.py", False, out)
        return
    jed = BUILD / f"_lc_{top}.jed"
    rc, out = run("assemble.py", f"build/{top}.json", pins_path, "--top", top,
                  "--device", device, "-o", str(jed))
    if rc != 0:
        check(f"[{top}] assemble.py", False, out)
        return

    pinmap = assemble.parse_pins(GAL / pins_path)
    mod = assemble.load_module(BUILD / f"{top}.json", top)
    outputs = assemble.extract_outputs(mod, pinmap)
    ins, clk = logicic.input_pins(pinmap, dev)
    sim = logicic.Sim(outputs, pinmap, dev)
    vectors = logicic.build_vectors(sim, ins, clk, dev, walk)
    fuses = assemble.read_jed_fuses(jed)

    bad = replay(dev, fuses, vectors, clk)
    check(f"[{top}] vectors agree with the fuse map ({len(vectors)} vectors)",
          not bad, "\n".join(bad[:8]))

    # Non-vacuity: every output must actually be asserted on somewhere.
    unchecked = sorted(p for p in sim.by_pin
                       if all(v[p - 1] not in ("H", "L", "Z") for v in vectors))
    check(f"[{top}] every output is checked by at least one vector",
          not unchecked, f"never checked: pins {unchecked}")


def never_drives(dev, fuses, pin):
    """From the fuses alone: can the OLMC on `pin` never drive it?"""
    i = dev.olmc_of_pin(pin)
    if dev.NAME == "GAL22V10":
        return not any(dev._row(fuses, dev.OLMC_START_ROW[i]))
    if fuses[dev.AC1_BASE + i] != 1:
        return False                    # AC1=0: an output (or /OE-enabled cell)
    if _galv8.mode_of(dev, fuses) == "simple":
        return True                     # AC1=1 in simple mode: a dedicated input
    return not any(_galv8._row(dev, fuses, i * dev.ROWS_PER_OLMC))   # OE row


def unused_float_complaints(dev, fuses, pinmap, vectors):
    named = {p for p, _ in pinmap.values()}
    bad = []
    for pin in range(dev.FIRST_OLMC_PIN, dev.LAST_OLMC_PIN + 1):
        if pin in named:
            continue
        toks = {v[pin - 1] for v in vectors}
        if toks != {"Z"}:
            bad.append(f"unused pin {pin}: vectors expect {sorted(toks)}, not Z")
        if not never_drives(dev, fuses, pin):
            bad.append(f"unused pin {pin}: the fuses let its cell drive it")
    return bad


def run_unused_float():
    """Every design the silicon gate runs on a 16V8/20V8/22V10."""
    for d in SILICON_DESIGNS:
        top, src, pins_path, device, walk = d[:5]
        dev = devices.get(device)
        rc, out = run("front.py", "--top", top, src, "-o", "build")
        jed = BUILD / f"_uf_{top}.jed"
        if rc == 0:
            rc, out = run("assemble.py", f"build/{top}.json", pins_path, "--top", top,
                          "--device", device, "-o", str(jed))
        if rc != 0:
            check(f"[{top}] builds", False, out)
            continue
        pinmap = assemble.parse_pins(GAL / pins_path)
        outputs = assemble.extract_outputs(assemble.load_module(BUILD / f"{top}.json",
                                                                top), pinmap)
        ins, clk = logicic.input_pins(pinmap, dev)
        vectors = logicic.build_vectors(logicic.Sim(outputs, pinmap, dev), ins, clk,
                                        dev, walk)
        n = sum(1 for p in range(dev.FIRST_OLMC_PIN, dev.LAST_OLMC_PIN + 1)
                if p not in {q for q, _ in pinmap.values()})
        bad = unused_float_complaints(dev, assemble.read_jed_fuses(jed), pinmap, vectors)
        check(f"[{top} {device}] {n} unused pins: Z in every vector, never driven "
              f"by the fuses", not bad, "\n".join(bad[:8]))


def run_unused_guard():
    """Prove the unused-pin check can FAIL: a cell left able to drive, and a
    vector that stops expecting Z, must each be caught."""
    dev = devices.get("GAL16V8")
    pinmap = assemble.parse_pins(GAL / "test/hwtest16.pins")
    outputs = assemble.extract_outputs(assemble.load_module(BUILD / "hwtest16.json",
                                                            "hwtest16"), pinmap)
    ins, clk = logicic.input_pins(pinmap, dev)
    vectors = logicic.build_vectors(logicic.Sim(outputs, pinmap, dev), ins, clk, dev, 0)
    fuses = assemble.read_jed_fuses(BUILD / "_uf_hwtest16.jed")
    check("[guard] hwtest16's unused pins pass as built",
          not unused_float_complaints(dev, fuses, pinmap, vectors))
    named = {p for p, _ in pinmap.values()}
    pin = next(p for p in range(dev.FIRST_OLMC_PIN, dev.LAST_OLMC_PIN + 1)
               if p not in named)
    driving = list(fuses)
    driving[dev.AC1_BASE + dev.olmc_of_pin(pin)] = 0          # left as an output
    check(f"[guard] an unused cell left able to drive (pin {pin}) IS caught",
          bool(unused_float_complaints(dev, driving, pinmap, vectors)))
    lax = [list(v) for v in vectors]
    lax[2][pin - 1] = "X"
    check(f"[guard] a vector that stops expecting Z on pin {pin} IS caught",
          bool(unused_float_complaints(dev, fuses, pinmap, lax)))


def run_mutation_guard():
    """Prove the comparison can FAIL. A gate that has never been seen to fail is
    not known to test anything -- so corrupt a vector and require a complaint."""
    dev = devices.get("GAL22V10")
    fuses = assemble.read_jed_fuses(BUILD / "_lc_hwtest.jed")
    pinmap = assemble.parse_pins(GAL / "test/hwtest.pins")
    mod = assemble.load_module(BUILD / "hwtest.json", "hwtest")
    outputs = assemble.extract_outputs(mod, pinmap)
    ins, clk = logicic.input_pins(pinmap, dev)
    sim = logicic.Sim(outputs, pinmap, dev)
    vectors = logicic.build_vectors(sim, ins, clk, dev, 0)
    check("[guard] clean hwtest vectors replay cleanly",
          not replay(dev, fuses, vectors, clk))
    corrupt = [list(v) for v in vectors]
    corrupt[3][13] = "H" if corrupt[3][13] == "L" else "L"   # flip pin 14
    check("[guard] a single flipped expectation IS caught",
          bool(replay(dev, fuses, corrupt, clk)))


def main():
    print("logicic_check: vector generator vs the fuse map (no third party)")
    for d in DESIGNS:
        run_design(*d)
    print()
    run_mutation_guard()
    print()
    run_unused_float()
    run_unused_guard()
    n, ok = len(_results), sum(_results)
    print(f"\nlogicic_check: {ok}/{n} checks passed")
    sys.exit(0 if ok == n else 1)


if __name__ == "__main__":
    main()
