#!/usr/bin/env python3
"""Generate a minipro logic-IC test file (`logicic.xml`) from a design.

Turns silicon validation into a command. minipro's `-T/--logic_test` applies a
list of per-pin vectors to the part in the programmer socket and reports any pin
whose measured level disagrees with the vector; `--logicic <file>` makes it read
a custom database, so we can hand it one we generated:

    python3 logicic.py build/<top>.json <top>.pins --top <top> \\
        --device GAL22V10 -o build/<top>.logicic.xml
    minipro -p <TOP> -T --logicic build/<top>.logicic.xml

THE EXPECTED VALUES COME FROM THE RTL, NOT FROM THE FUSE MAP. That is the whole
point. Deriving them from `dev.decode()` would only prove the silicon agrees with
our model of what the fuses mean -- and when `assemble` and `decode` share a wrong
belief, such a test passes while the chip is wrong (this repo has shipped that bug
three times). Reading the netlist instead makes the loop
RTL -> assemble -> jed -> programmed part -> measured, with the fuse model nowhere
in the expected values, so a shared-model error shows up as a failing vector.

Vector format (one token per pin, pin 1..N in order):

    0 1   drive the pin low / high        H L   expect the pin high / low
    C     pulse the clock                 Z     expect high-impedance
    X     don't care (not driven)         G V   GND / Vcc

Unused DEDICATED-INPUT pins are driven to 0 rather than left X: a floating CMOS
input can oscillate and burn current. Unused I/O (OLMC) pins are expected Z on the
16V8, 20V8 and 22V10: the assembler leaves every cell the design does not use
unable to drive, so a pin that drives is a failure. minipro checks a
Z in two passes, pulled up and pulled down.

Registers power up UNKNOWN. A flop's outputs are emitted as X until the sequence
has determined it (an async reset/set fires, or it is clocked from known inputs),
so an unknown power-up state cannot produce a false failure.

A TESTBENCH TRACE INSTEAD (`--trace build/<top>.truth`, what `TEST_ARGS :=
--sequential` selects in a project): the vectors are the rows the project's
testbench wrote, in order -- the ATF15xx flow's file and format
(synth/atf15xx/logicic.py), except that `x` is accepted here. Columns are named by `.pins` row order: `in` and
`clk` rows are the driven columns, `out` rows the checked ones. The clock is an
ordinary driven LEVEL, so an edge is the change between two rows and a row with
the clock high is read between the edges. A `C` pulse holds both edges and so
cannot show which one a register uses; a trace can.

minipro plays the list twice in one powered run, so register state carries from
the end of the first pass into the second: the trace must end in the state it
began in. An output column may hold `x` -- what iverilog prints for state the
RTL does not know yet -- and that row does not check the pin.
"""

import argparse
import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assemble
import devices

# Enumerate every input combination up to this many inputs; above it, sample.
EXHAUSTIVE_CAP = 12
SAMPLE_VECTORS = 2048


# ---- simulation -------------------------------------------------------------

class Sim:
    """Temporal model of one assembled design, in LOGICAL pin polarity.

    `assemble.extract_outputs` hands us each output's cover in the polarity the
    RTL means, so a literal on a pin always denotes that pin's logical value and
    the flop-level polarity tricks (an active-low macrocell, the async-set
    encoding) stay where they belong -- in the fuse writer, not here.

    The flop stores S; the pad shows S ^ inverted. Modelling it at flop level is
    what makes the async controls come out right without a special case: the
    global AR always clears S to 0, so it reads 0 at an active-high pad and 1 at
    an active-low one -- which IS the async set."""

    def __init__(self, outputs, pinmap, dev):
        self.outs = outputs
        self.dev = dev
        self.pin_of = {s: p for s, (p, _) in pinmap.items()}
        self.by_pin = {self.pin_of[s]: o for s, o in outputs.items()}
        # Bidirectional pins. Their direction is NOT extra state to guess: the
        # design's own OE term decides it every vector. Where the device drives,
        # we sense; where it does not, the tester drives and the pad feeds the
        # array as an ordinary input.
        self.ios = {p for s, (p, role) in pinmap.items() if role == "io"}
        self.regs = {p for p, o in self.by_pin.items() if o.registered}
        # Flop S starts UNKNOWN. A power-up value is not ours to assume: a
        # datasheet POR is conditional on the Vcc ramp and a programmer socket
        # promises nothing, so state is derived by asserting the design's own
        # async reset (see reset_drive) or it stays unknown and prints X.
        self.state = {p: None for p in self.regs}      # flop S; None = unknown

    # -- combinational evaluation --
    def _lit(self, pin, vals):
        v = vals.get(pin)
        return None if v is None else v

    def _sop(self, terms, vals):
        """Evaluate an SOP; None if any literal it still needs is unknown."""
        result = False
        unknown = False
        for term in terms:
            # Scan the WHOLE term: one false literal makes it false no matter how
            # many others are unknown. Bailing on the first unknown instead made
            # the generator needlessly blind -- cnt3r's sync reset zeroes every D
            # through a `!rst` literal, but the covers list the (still unknown)
            # Q literals first, so the term read as unknown and the design looked
            # untestable when it is not.
            t = True
            for pin, neg in term:
                v = self._lit(pin, vals)
                if v is None:
                    t = None                           # unknown so far; keep looking
                elif v == neg:                         # literal is false -> term is
                    t = False
                    break
            if t is None:
                unknown = True
            elif t:
                return True                            # a true term wins outright
        return None if unknown else result

    def _pad_of_reg(self, pin):
        s = self.state[pin]
        return None if s is None else (s != self.by_pin[pin].inverted)

    def settle(self, drive):
        """{pin: bool|None} for every pin, given driven inputs + register state.
        Combinational outputs are iterated to a fixed point (a PLD may read an I/O
        pin back into another cone); a design that will not settle is an error."""
        vals = dict(drive)
        for p in self.regs:
            vals[p] = self._pad_of_reg(p)
        comb = [p for p in self.by_pin if p not in self.regs]
        for _ in range(len(comb) + 2):
            changed = False
            for p in comb:
                o = self.by_pin[p]
                if o.oe_term is not None and self._sop([o.oe_term], vals) is False:
                    # Device not driving. On a plain output that is hi-Z and there
                    # is nothing to read back; on an `io` the TESTER drives, and
                    # that value is what the array sees.
                    new = drive.get(p) if p in self.ios else None
                else:
                    s = self._sop(o.terms, vals)
                    new = None if s is None else (s != o.inverted)
                if vals.get(p, "unset") != new:
                    vals[p] = new
                    changed = True
            if not changed:
                return vals
        sys.exit("logicic: combinational feedback does not settle "
                 "(a comb loop through an I/O pin?)")

    def driven(self, pin, vals):
        """Is `pin` actually driven by the device in this state? (False = hi-Z)"""
        o = self.by_pin.get(pin)
        if o is None or o.oe_term is None:
            return o is not None
        return self._sop([o.oe_term], vals) is not False

    def apply_async(self, vals):
        """The global AR is asynchronous: it holds S at 0 while its term is true,
        clock or no clock. Returns True if it fired."""
        for p in self.regs:
            ar = self.by_pin[p].async_reset
            if ar is not None and self._sop([ar], vals) is True:
                self.state[p] = False
        return any(self.by_pin[p].async_reset is not None
                   and self._sop([self.by_pin[p].async_reset], vals) is True
                   for p in self.regs)

    def clock(self, vals):
        """One rising edge: every flop samples simultaneously from `vals`."""
        nxt = {}
        for p in self.regs:
            o = self.by_pin[p]
            if o.async_reset is not None and self._sop([o.async_reset], vals) is True:
                nxt[p] = False                          # AR wins over the edge
            elif o.sync_preset is not None and self._sop([o.sync_preset], vals) is True:
                nxt[p] = True                           # SP sets the flop on the edge
            else:
                nxt[p] = self._sop(o.terms, vals)       # may be None (unknown)
        self.state.update(nxt)


# ---- vector generation ------------------------------------------------------

def unused_io(dev):
    """The expectation for an OLMC pin the design does not name: Z, it must
    float (measured on the 16V8, 20V8 and 22V10)."""
    return "Z"


def input_pins(pinmap, dev):
    """(swept pins, clock pin or None).

    `io` pins join the sweep. A bidirectional pin's direction is not free state to
    guess at -- the design's OE term fixes it for every vector -- so the swept
    value is simply what the TESTER drives during the vectors where the device has
    let go of the pad. In the vectors where the device drives, the swept bit is
    ignored and the pin is sensed instead."""
    ins, clk = [], None
    for sig, (pin, role) in sorted(pinmap.items(), key=lambda kv: kv[1][0]):
        if role in ("in", "io"):
            ins.append(pin)
        elif role == "clk":
            clk = pin
    return ins, clk


def combinations(n, cap=EXHAUSTIVE_CAP, sample=SAMPLE_VECTORS):
    """Exhaustive input sweep when it is small enough, else a deterministic
    sample (seeded, so a failing vector id is reproducible)."""
    if n <= cap:
        return [tuple(bool(v >> k & 1) for k in range(n)) for v in range(1 << n)]
    import random
    rng = random.Random(0xA5E7)
    seen = {tuple(bool(v >> k & 1) for k in range(n))
            for v in (0, (1 << n) - 1)}
    while len(seen) < sample:
        seen.add(tuple(rng.getrandbits(1) == 1 for _ in range(n)))
    return sorted(seen)


def _assert_drive(sim, ins, field):
    """Input assignment making the shared global control `field` true, or None."""
    terms = {tuple(sorted(getattr(o, field))) for o in sim.outs.values()
             if getattr(o, field) is not None}
    if len(terms) != 1:                        # no such control in this design
        return None
    drive = {}
    for pin, neg in next(iter(terms)):
        if pin not in ins:                     # fed from logic, not a drivable pin
            return None
        drive[pin] = not neg
    return drive


def establish_state(sim, ins):
    """(drive, needs_clock) that puts every flop in a KNOWN state, or None.

    This is how a start state is DERIVED rather than assumed. The async reset
    settles the flops with no clock at all; a sync preset does the same on one
    edge. Either way the vectors CREATE the state they then rely on -- no claim
    about power-up behaviour is made anywhere."""
    ar = _assert_drive(sim, ins, "async_reset")
    if ar is not None:
        return ar, False
    sp = _assert_drive(sim, ins, "sync_preset")
    if sp is not None:
        return sp, True                        # SP is clocked, unlike AR
    return None


def build_vectors(sim, ins, clk, dev, walk=0, toggle=(), high=()):
    """A leading state-establishing vector, one vector per input combination, and
    `walk` extra clock pulses at the end.

    The leading vector asserts the design's own async reset where it has one, so
    every later expectation rests on a state the vectors CREATED. A design with
    no async control cannot be put in a known state from the pins, and its
    registers stay unknown and print X. A power-up value must not be assumed: a
    correct counter that powers up at 3 instead of 0 would be reported as broken.

    The trailing walk exists for state machines with few or no inputs -- a
    free-running counter has NOTHING to sweep, so without extra pulses the whole
    test would be a single vector."""
    vectors = []
    base = dict.fromkeys(ins, False)
    est = establish_state(sim, ins)
    if est is not None:
        ctl, needs_clock = est
        drive = {**base, **ctl}                # pin keys are ints, not kwargs
        vectors.append(step(sim, dev, drive, clk if needs_clock else None))
    elif clk is not None:
        vectors.append(render(sim, dev, base, None, sim.settle(base)))
    for combo in combinations(len(ins)):
        drive = dict(zip(ins, combo))
        vectors.append(step(sim, dev, drive, clk))
    for k in range(walk):
        # `toggle` pins alternate through the walk: a second clock on an
        # ordinary input gets an edge every other step, with nothing else moving.
        # `high` pins are held high instead of low (an active-low reset).
        vectors.append(step(sim, dev, {**base, **{p: True for p in high},
                                       **{p: bool(k & 1) for p in toggle}}, clk))
    return vectors


def step(sim, dev, drive, clk):
    """Settle, apply async controls, optionally clock, and render one vector."""
    vals = sim.settle(drive)
    if hasattr(sim, "input_edges"):            # a clock on an ordinary input
        sim.input_edges(vals)
        vals = sim.settle(drive)
    sim.apply_async(vals)                      # async controls act immediately
    vals = sim.settle(drive)                   # ...re-settle with the new state
    if clk is not None:
        sim.clock(vals)
        vals = sim.settle(drive)
    if hasattr(sim, "end_vector"):
        sim.end_vector(vals)
    return render(sim, dev, drive, clk, vals)


def render(sim, dev, drive, clk, vals):
    """One vector's per-pin tokens."""
    toks = []
    for pin in range(1, dev.NUM_PINS + 1):
        if pin == dev.GND_PIN:
            toks.append("G")
        elif pin == dev.VCC_PIN:
            toks.append("V")
        elif pin == clk:
            toks.append("C")
        elif pin in sim.ios:
            # Decided BEFORE the plain-input branch: an io pin is in `drive`, but
            # only the vectors where the device has released the pad are actually
            # driven. Where it drives, sense instead -- the swept bit is moot.
            if sim.driven(pin, vals):
                v = vals.get(pin)
                toks.append("X" if v is None else ("H" if v else "L"))
            else:
                toks.append("1" if drive.get(pin) else "0")
        elif pin in drive:
            toks.append("1" if drive[pin] else "0")
        elif pin in sim.by_pin:                        # an output of this design
            v = vals.get(pin)
            if not sim.driven(pin, vals):
                toks.append("Z")
            elif v is None:
                toks.append("X")                       # register state not yet known
            else:
                toks.append("H" if v else "L")
        elif dev.FIRST_OLMC_PIN <= pin <= dev.LAST_OLMC_PIN:
            toks.append(unused_io(dev))                # unused I/O: must float
        else:
            toks.append("0")                           # unused input: never float
    return toks


# ---- a testbench's trace ----------------------------------------------------

TRACE_IN = "01"
TRACE_OUT = "01zx"
TRACE_TOKEN = {"1": "H", "0": "L", "z": "Z", "x": "X"}


def load_trace(path):
    """`build/<top>.truth` -> [(in_bits, out_bits)]. Each character is checked:
    a character nobody meant must not become an expectation."""
    if not Path(path).exists():
        sys.exit(f"logicic: no {path} -- `make sim` writes it, if the testbench "
                 f"does (see synth/gal/test/cntr_tb.v)")
    rows = []
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        f = line.split()
        if len(f) != 2:
            sys.exit(f"logicic: {path} line {n}: expected `<inputs> <outputs>`, "
                     f"got {line!r}")
        f[1] = f[1].lower()
        for field, alphabet, what in ((f[0], TRACE_IN, "input"),
                                      (f[1], TRACE_OUT, "output")):
            bad = sorted({c for c in field if c not in alphabet})
            if bad:
                sys.exit(f"logicic: {path} line {n}: {', '.join(map(repr, bad))} in "
                         f"the {what} column(s); {what} columns take "
                         f"{'/'.join(alphabet)}")
        rows.append((f[0], f[1]))
    if not rows:
        sys.exit(f"logicic: no rows in {path}")
    return rows


def trace_columns(pinmap):
    """(driven pins, checked pins) in `.pins` row order -- the trace's columns."""
    io = [s for s, (_, role) in pinmap.items() if role == "io"]
    if io:
        sys.exit(f"logicic: --trace refuses `io` rows ({', '.join(io)}): a column "
                 f"cannot say when the tester must let go of the pad")
    ins = [p for p, role in pinmap.values() if role in ("in", "clk")]
    outs = [p for p, role in pinmap.values() if role == "out"]
    return ins, outs


def trace_vectors(pinmap, dev, rows, path):
    """One vector per trace row. Pins the trace does not name are treated as in
    the sweep: unused I/O Z, unused dedicated inputs 0."""
    ins, outs = trace_columns(pinmap)
    for k, (ib, ob) in enumerate(rows):
        if len(ib) != len(ins) or len(ob) != len(outs):
            sys.exit(f"logicic: {path} row {k} has {len(ib)} input and {len(ob)} "
                     f"output columns; the .pins has {len(ins)} in/clk and "
                     f"{len(outs)} out rows")
    in_col = {p: i for i, p in enumerate(ins)}
    out_col = {p: i for i, p in enumerate(outs)}
    vectors = []
    for ib, ob in rows:
        toks = []
        for pin in range(1, dev.NUM_PINS + 1):
            if pin == dev.GND_PIN:
                toks.append("G")
            elif pin == dev.VCC_PIN:
                toks.append("V")
            elif pin in in_col:
                toks.append(ib[in_col[pin]])
            elif pin in out_col:
                toks.append(TRACE_TOKEN[ob[out_col[pin]]])
            elif dev.FIRST_OLMC_PIN <= pin <= dev.LAST_OLMC_PIN:
                toks.append(unused_io(dev))
            else:
                toks.append("0")
        vectors.append(toks)
    return vectors, outs


# ---- emit -------------------------------------------------------------------

def emit(name, dev, vectors, voltage="5V"):
    width = max(2, len(str(len(vectors) - 1)))
    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             "<logicic>",
             '  <database type="LOGIC">',
             '    <manufacturer name="synth/gal">',
             f'      <ic name={quoteattr(name)} type="5" '
             f'voltage={quoteattr(voltage)} pins="{dev.NUM_PINS}">']
    for i, toks in enumerate(vectors):
        lines.append(f'        <vector id="{i:0{width}d}"> '
                     + " ".join(toks) + " </vector>")
    lines += ["      </ic>", "    </manufacturer>", "  </database>", "</logicic>", ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("json")
    ap.add_argument("pins")
    ap.add_argument("--top", required=True)
    ap.add_argument("--device", default="GAL22V10")
    ap.add_argument("--name", help="IC name for minipro -p (default: TOP upper)")
    ap.add_argument("--voltage", default="5V")
    ap.add_argument("--clock-walk", type=int, default=0, metavar="N",
                    help="extra clock pulses after the input sweep, inputs held "
                         "low; needed to exercise a state machine with few or no "
                         "inputs (a counter has nothing to sweep)")
    ap.add_argument("--walk-toggle", type=int, action="append", default=[],
                    metavar="PIN", help="toggle this input pin on every walk step "
                    "(a second clock on an ordinary pin); repeatable")
    ap.add_argument("--walk-high", type=int, action="append", default=[],
                    metavar="PIN", help="hold this input pin HIGH through the walk "
                    "(e.g. an active-low reset); repeatable")
    ap.add_argument("--trace", metavar="TRUTH",
                    help="take the vectors from this testbench trace instead of "
                         "the sweep (see the module docstring)")
    ap.add_argument("--repeat", type=int, default=1, metavar="N",
                    help="with --trace: play the trace N times")
    ap.add_argument("--allow-unchecked", action="store_true",
                    help="emit the file even though some outputs are never "
                         "checked (the result cannot validate those pins)")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()

    dev = devices.get(a.device)
    pinmap = assemble.parse_pins(a.pins)
    if a.trace:
        return main_trace(a, dev, pinmap)
    if a.repeat != 1:
        sys.exit("logicic: --repeat needs --trace (a sweep carries register "
                 "state from one vector to the next)")
    ins, clk = input_pins(pinmap, dev)
    mod = assemble.load_module(a.json, a.top)
    pinmap = assemble.bind_pins(pinmap, mod)
    outputs = assemble.extract_outputs(mod, pinmap)
    sim = Sim(outputs, pinmap, dev)
    vectors = build_vectors(sim, ins, clk, dev, a.clock_walk, a.walk_toggle, a.walk_high)

    name = a.name or a.top.upper()
    xml = emit(name, dev, vectors, a.voltage)
    out = Path(a.out) if a.out else Path(f"{a.top}.logicic.xml")
    out.write_text(xml)

    print(f"logicic: {a.top} -> {out}  ({len(vectors)} vectors, "
          f"{len(ins)} inputs{', clocked' if clk else ''}, {dev.NAME})")
    print(f"  minipro -p {name} -T --logicic {out}")

    # A registered pin that is never asserted on was never checked. Say so
    # loudly: the file still runs and still passes, but it proves nothing about
    # the registers, and a silently vacuous test is worse than no test. Z counts
    # as a real check -- "this pin is not driving" is an assertion about the
    # output enable that holds whatever the register happens to contain.
    blind = sorted(p for p in sim.regs
                   if all(v[p - 1] not in ("H", "L", "Z") for v in vectors))
    if blind:
        pins = ", ".join(f"pin {p}" for p in blind)
        print(f"  UNTESTABLE: {pins} never checked -- the registers are never in "
              f"a state these vectors can predict.\n"
              f"  {a.top} has no async reset or sync preset reachable from an "
              f"input pin, so nothing here can put it in a known state.\n"
              f"  Give the design a reset to make it testable; a power-up value is "
              f"NOT safe to assume.", file=sys.stderr)
        # Exit nonzero: a file asserting no pin level makes minipro report "Logic
        # test successful", so a vacuous test must fail here, not pass there.
        if not a.allow_unchecked:
            sys.exit(2)


def main_trace(a, dev, pinmap):
    walk = [f for f, v in (("--clock-walk", a.clock_walk), ("--walk-toggle", a.walk_toggle),
                           ("--walk-high", a.walk_high)) if v]
    if walk:
        sys.exit(f"logicic: with --trace the testbench decides every row; "
                 f"drop {', '.join(walk)}")
    if a.repeat < 1:
        sys.exit("logicic: --repeat must be at least 1")
    rows = load_trace(a.trace)
    vectors, outs = trace_vectors(pinmap, dev, rows, a.trace)
    vectors = vectors * a.repeat
    name = a.name or a.top.upper()
    out = Path(a.out) if a.out else Path(f"{a.top}.logicic.xml")
    out.write_text(emit(name, dev, vectors, a.voltage))

    sig = {p: s for s, (p, _) in pinmap.items()}
    ins, _ = trace_columns(pinmap)
    print(f"logicic: {a.top} -> {out}  ({len(vectors)} vectors = {len(rows)} trace "
          f"rows x {a.repeat}, {dev.NAME})")
    print(f"  driven : {' '.join(f'{sig[p]}=pin{p}' for p in ins)}")
    print(f"  checked: {' '.join(f'{sig[p]}=pin{p}' for p in outs)}")
    print(f"  minipro -p {name} -T --logicic {out}")

    # An output the trace never states is not tested, and minipro would still
    # call the run successful.
    blind = [p for p in outs if all(v[p - 1] == "X" for v in vectors)]
    if blind:
        print(f"  UNTESTABLE: never checked, x in every row of {a.trace}: "
              f"{', '.join(f'{sig[p]} (pin {p})' for p in blind)}", file=sys.stderr)
        if not a.allow_unchecked:
            sys.exit(2)


if __name__ == "__main__":
    main()
