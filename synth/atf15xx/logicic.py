#!/usr/bin/env python3
"""Generate a minipro logic-IC test file for an ATF15xx breakout in the TL866 socket.

Runs on the host with the standard library only, and touches no hardware: it
writes an XML file that `minipro -T` plays at the part.

    python3 synth/atf15xx/logicic.py <top>.pins build/<top>.truth \\
        --top <top> -o build/<top>.logicic.xml
    minipro -p <TOP> -T --logicic build/<top>.logicic.xml

EXPECTATIONS COME FROM THE RTL. `build/<top>.truth` is written by the project's
iverilog testbench, so the fuse model has no part in the expected values. A test
derived from a fuse decode would pass whenever the assembler and the decoder
share a wrong belief.

The truth table's columns are named by `<top>.pins`: `in` rows in file order are
the input columns, `out` rows the output columns. Their counts are checked
against the table, and the mapping is printed.

Vector format (one token per DIP pin, 1..40):

    0 1   drive low / high      H L   expect high / low
    X     not driven            G V   GND / Vcc
    Z     expect hi-Z (a `z` in an output column)

`X` IS NOT NEUTRAL. minipro plays the list twice, once with a weak pull-up on
the socket and once with a weak pull-down; that is how it tells H from L from Z.
The pull reaches `X` pins too, so a design input left at `X` is seen as 1 in one
pass and 0 in the other: `--park float` means "weakly pulled both ways". But `X`
never drives, which is what the JTAG pins need, since the adaptor is wired to the
same four pins.

COMBINATIONAL by default: one row per input combination, order irrelevant.
`--sequential` reads the table as an ordered TRACE instead: each row drives every
pin, the clock included as a level, so a clock edge is the change between two
rows. (minipro's own `C` token pulses a pin through both edges, so it cannot tell
a rising-edge design from a falling-edge one.)

A trace must be a CLOSED LOOP. minipro plays the list twice in one powered run,
so register state carries from the end of the first pass into the second, and
`--repeat` stacks more copies. Begin and end with the reset asserted, and have
the testbench run the sequence twice and require both passes to agree.

`io` PADS. An `io` row is a column in both fields, in `.pins` order within each:
the input field says what the tester drives on that row (`0`, `1`, or `-` for
not driving), the output field what it checks (`0`, `1`, `z`, or `-`). On every
row exactly one side is `-`, and `-` is refused in any other column. A pad may
not go from tester-driven to CPLD-driven, or back, without a released (`z`) row
between, so the two never drive at once. The check wraps from the last row to
the first, as minipro plays the list.

RESERVED PINS, all derived from the board map:
  * GND and VCC pins get G/V.
  * The oscillator (OSC), and any pin sharing its TQFP pin (DIP 38 = GCLK1,
    joined to DIP 39 by a cuttable jumper), are never driven: they stay X. A
    `clk` row there is accepted with --sequential: the board clocks the design,
    the trace has no column for it, and every vector spans many clock edges, so
    the testbench writes x for any output that depends on how many
    (examples/counter/counter_tb.v).
  * TDI/TMS/TDO/TCK stay X while the JTAG cable is attached (`--jtag attached`,
    the default). `--jtag detached` makes them ordinary I/O.

UNUSED PINS are driven low by default (`--park`). `--park z` instead expects
every unused I/O pad to float, which checks that the fit leaves it undriven;
input-only pads stay driven low. A `.pins` with `auto` rows is refused: an
unplaced signal has no column, and the fitter may have put it on a pin this test
would drive.
"""
import argparse
import os
import re
import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pinsfile                                              # noqa: E402

REPO = Path(__file__).resolve().parents[2]
BOARD_MAP = pinsfile.BOARDS_DIR / "breakout-map.txt"
NUM_PINS = 40
JTAG_SIGNALS = ("TDI", "TMS", "TDO", "TCK")


# ---- the board -------------------------------------------------------------

class Slot:
    """One DIP pin of the breakout, as the board map describes it."""

    def __init__(self, dip, tqfp, label, kind):
        self.dip, self.tqfp, self.label, self.kind = dip, tqfp, label, kind

    def __repr__(self):                                    # pragma: no cover
        return f"<DIP{self.dip} TQFP{self.tqfp} {self.label} {self.kind}>"


def parse_board(path=BOARD_MAP):
    """Parse the breakout board map -> {dip: Slot}, DIP keyed as an int.

    The file format lives in `pinsfile.parse_board` -- one parser, so a `.pins`
    saying `board breakout` and this file's vector columns cannot end up
    disagreeing about where DIP 5 goes. What stays HERE is what is specific to
    this board in this socket: the DIP numbering, the completeness check over all
    40 pins, and the jumper derivation below.
    """
    try:
        board = pinsfile.parse_board(path, "breakout")
    except pinsfile.PinsError as e:
        raise SystemExit(f"logicic: {e}")

    slots = {}
    for key, s in board.slots.items():
        if not key.isdigit():
            raise SystemExit(f"logicic: {path}: DIP pins are numbered; "
                             f"got board pin {key!r}")
        slots[int(key)] = Slot(int(key), s.tqfp, s.label, s.kind)

    missing = [p for p in range(1, NUM_PINS + 1) if p not in slots]
    if missing:
        raise SystemExit(f"logicic: {path} has no row for DIP {missing}")

    # An I/O sharing the oscillator's TQFP pin is tied to it by the jumper, so
    # it is an active driver too. Derived, not listed: cut the jumper and edit
    # one row and this stops reserving DIP 38 on its own.
    osc_tqfp = {s.tqfp for s in slots.values() if s.kind == "osc"}
    for s in slots.values():
        if s.kind == "io" and s.tqfp in osc_tqfp:
            s.kind = "osc"
    return slots


def reserved_reason(slot, jtag_attached):
    """Why this pin may not carry a design signal, or None if it may."""
    if slot.kind == "gnd":
        return "GND"
    if slot.kind == "vcc":
        return "VCC"
    if slot.kind == "osc":
        return "the board oscillator drives it"
    if jtag_attached and any(j in slot.label for j in JTAG_SIGNALS):
        return "the JTAG cable is attached (--jtag detached frees it)"
    return None


# ---- the design ------------------------------------------------------------

def board_map_for(pins_path, explicit=None):
    """Which board map a `.pins` is tested through.

    The `.pins`'s own `board` line decides, so the vectors land on the pins the
    fitter placed the design on. A `.pins` without a `board` line is in TQFP
    numbers and is tested through `--board-map`, else the breakout. A
    `--board-map` naming a different file from the `.pins`'s board is refused."""
    try:
        board = pinsfile.load(pins_path).board
    except pinsfile.PinsError as e:
        raise SystemExit(f"logicic: {e}")
    if board is None:
        return Path(explicit) if explicit else BOARD_MAP
    if explicit and Path(explicit).resolve() != Path(board.path).resolve():
        raise SystemExit(
            f"logicic: {pins_path} names board `{board.name}` ({board.path}), "
            f"but --board-map says {explicit}.\n"
            f"        The design was fitted through the first; testing it through "
            f"the second would drive and check the wrong pins.")
    return Path(board.path)


def parse_pins(path):
    """Parse `<top>.pins` -> [(signal, tqfp_or_None, role)] in FILE ORDER.

    File order matters: it names the truth table's columns. Pins come back as
    TQFP whether the file wrote them that way or under a `board <name>` line;
    this file maps TQFP -> DIP through its own board table.
    """
    try:
        spec = pinsfile.load(path)
    except pinsfile.PinsError as e:
        raise SystemExit(f"logicic: {e}")
    rows = [(r.signal, r.pin, r.role) for r in spec.rows]
    if not rows:
        raise SystemExit(f"logicic: no pin rows in {path}")
    return rows


IN_ALPHABET = "01-"          # `-`: an io pin the tester is not driving
OUT_ALPHABET = "01zZxX-"     # `x`: not checked; `-`: an io pin the tester is not checking


def load_truth(path):
    """Parse `build/<top>.truth` -> [(in_bits, out_bits)] as strings.

    Every character is validated, so nothing a testbench wrote is misread. An
    input column is `0` or `1`: the tester drives a definite level (`X` would be
    pulled both ways). An output column may also be `z`, a real hi-Z expectation,
    or `x`, not checked. `-` passes here and is policed per column by `check_io`,
    which knows which columns are `io` pads.
    """
    if not Path(path).exists():
        raise SystemExit(f"logicic: no {path} -- the testbench writes it during "
                         f"`make sim`, if it writes one")
    rows = []
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        f = line.split()
        if len(f) != 2:
            raise SystemExit(f"logicic: {path}: expected `<inputs> <outputs>`, "
                             f"got {line!r}")
        for field, alphabet, what in ((f[0], IN_ALPHABET, "input"),
                                      (f[1], OUT_ALPHABET, "output")):
            bad = sorted({c for c in field if c not in alphabet})
            if bad:
                raise SystemExit(
                    f"logicic: {path} line {n}: {', '.join(repr(c) for c in bad)} "
                    f"in the {what} column(s) of {line!r}.\n"
                    f"        {what.capitalize()} columns accept "
                    f"{'/'.join(alphabet[:2])}"
                    + ("" if what == "input" else ", `z` (a hi-Z expectation) and "
                       "`x` (not checked)")
                    + " (and `-` in an io pad's column). Refused by name rather than\n"
                      "        turned into a 0 -- an expectation nobody wrote is "
                      "worse than no test.")
        rows.append((f[0], f[1].lower()))
    if not rows:
        raise SystemExit(f"logicic: no rows in {path} -- run `make sim` first")
    return rows


# ---- vectors ---------------------------------------------------------------

PARK_TOK = {"low": "0", "high": "1", "float": "X", "z": "Z"}


def input_only(slot):
    """An input-only pad (`IN<n>` in the board map: TQFP 37-40) has no macrocell
    behind it, so it can never drive and `--park z` has nothing to check there."""
    return slot.label.startswith("IN")
# `z` is a real expectation: a released pad reads high in the pulled-up pass and
# low in the pulled-down one. `x` is not checked.
OUT_TOKEN = {"1": "H", "0": "L", "z": "Z", "x": "X"}


def check_io(truth, ins, outs, io_sigs, path="the truth table"):
    """Refuse a trace whose `io` columns are unsafe or unmeaning.

    `-` belongs only in an io pad's columns. On each row an io pad is driven by
    the tester or checked, never both and never neither. And between a row where
    the tester drives a pad and a row where the CPLD is expected to drive it
    (`0`/`1` in the output field) -- either way round, and from the last row back
    to the first -- there must be a released row: otherwise both may drive at
    once during the change. Exits naming the pad and the rows."""
    in_idx = {s: i for i, (s, _d) in enumerate(ins)}
    out_idx = {s: i for i, (s, _d) in enumerate(outs)}
    for r, (ib, ob) in enumerate(truth):
        for s, i in in_idx.items():
            if ib[i] == "-" and s not in io_sigs:
                raise SystemExit(f"logicic: {path} row {r}: `-` in the input column "
                                 f"of {s}, which is not an io pad.")
        for s, i in out_idx.items():
            if ob[i] == "-" and s not in io_sigs:
                raise SystemExit(f"logicic: {path} row {r}: `-` in the output column "
                                 f"of {s}, which is not an io pad.")
    for s in io_sigs:
        state = []
        for r, (ib, ob) in enumerate(truth):
            drive, check = ib[in_idx[s]], ob[out_idx[s]]
            if (drive == "-") == (check == "-"):
                raise SystemExit(
                    f"logicic: {path} row {r}: io pad {s} is "
                    f"{'neither driven nor checked' if drive == '-' else 'both driven and checked'}"
                    f" (input `{drive}`, output `{check}`). Exactly one side is `-`.")
            state.append("tester" if drive != "-" else
                         "released" if check == "z" else "cpld")
        for r in range(len(state)):
            a, b = state[r - 1], state[r]        # r - 1 = -1 wraps to the last row
            if {a, b} == {"tester", "cpld"}:
                raise SystemExit(
                    f"logicic: {path}: io pad {s} goes from {a}-driven (row "
                    f"{(r - 1) % len(state)}) to {b}-driven (row {r}) with no "
                    f"released row between.\n        Put a row that releases it "
                    f"(input `-`, output `z`) there, or both may drive at once.")


def build_vectors(slots, ins, outs, truth, park, jtag_attached, overrides=None):
    """One token per DIP pin, per truth row.

    `ins`/`outs` are [(signal, dip)] in truth-column order.

    `overrides` is {tqfp: park mode} for pins that should not follow `park`.
    The park level is a measurement variable: state it with a result. An `X`
    pin is pulled high in the tester's first pass and low in its second.
    """
    in_col = {dip: i for i, (_, dip) in enumerate(ins)}
    out_col = {dip: i for i, (_, dip) in enumerate(outs)}
    used = set(in_col) | set(out_col)
    idle = {d for d, s in slots.items()
            if s.kind == "io" and d not in used
            and reserved_reason(s, jtag_attached) is None}
    park_tok = PARK_TOK[park]
    tok_for = {}
    for tqfp, mode in (overrides or {}).items():
        dip = next((d for d, s in slots.items() if s.tqfp == tqfp), None)
        if dip is None:
            raise SystemExit(f"logicic: TQFP {tqfp} is not on the breakout")
        if dip not in idle:
            why = ("it carries a design signal" if dip in used
                   else reserved_reason(slots[dip], jtag_attached) or "it is not I/O")
            raise SystemExit(f"logicic: cannot park TQFP {tqfp} (DIP {dip}) -- {why}")
        tok_for[dip] = PARK_TOK[mode]

    vectors = []
    for in_bits, out_bits in truth:
        toks = []
        for dip in range(1, NUM_PINS + 1):
            slot = slots[dip]
            if slot.kind == "gnd":
                toks.append("G")
            elif slot.kind == "vcc":
                toks.append("V")
            elif dip in in_col and in_bits[in_col[dip]] != "-":
                toks.append(in_bits[in_col[dip]])     # the tester drives it
            elif dip in out_col:
                toks.append(OUT_TOKEN[out_bits[out_col[dip]]])
            elif dip in idle:
                # --park z checks the I/O pads; an input-only pad stays driven
                # low rather than being left to the tester's pulls.
                default = "0" if park == "z" and input_only(slot) else park_tok
                toks.append(tok_for.get(dip, default))
            else:
                toks.append("X")                 # oscillator, JTAG
        vectors.append(toks)
    return vectors, idle


def emit(name, vectors, voltage="5V"):
    width = max(2, len(str(len(vectors) - 1)))
    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             "<logicic>",
             '  <database type="LOGIC">',
             '    <manufacturer name="synth/atf15xx">',
             f'      <ic name={quoteattr(name)} type="5" '
             f'voltage={quoteattr(voltage)} pins="{NUM_PINS}">']
    for i, toks in enumerate(vectors):
        lines.append(f'        <vector id="{i:0{width}d}"> '
                     + " ".join(toks) + " </vector>")
    lines += ["      </ic>", "    </manufacturer>", "  </database>", "</logicic>", ""]
    return "\n".join(lines)


# ---- driver ----------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pins", help="the project's <top>.pins")
    ap.add_argument("truth", help="build/<top>.truth, written by `make sim`")
    ap.add_argument("--top", required=True)
    ap.add_argument("--name", help="IC name for `minipro -p` (default: TOP upper)")
    ap.add_argument("--voltage", default="5V")
    ap.add_argument("--jtag", choices=["attached", "detached"], default="attached",
                    help="attached (default): TDI/TMS/TDO/TCK are left alone. "
                         "detached: they become ordinary drivable I/O -- only "
                         "correct with the cable physically off the header.")
    ap.add_argument("--park", choices=["low", "high", "float", "z"], default="low",
                    help="what to do with board pins the design does not use. "
                         "low (default). NOTE `float` does not float a pin: an X "
                         "pin is weakly pulled high in the tester's first pass "
                         "and low in its second, so the device sees it BOTH ways. "
                         "z: EXPECT every unused I/O pad to float (`Z`), which "
                         "checks that the fit leaves it undriven; input-only pads "
                         "stay driven low. The keeper does not change it: the "
                         "TL866's pulls overpower it.")
    ap.add_argument("--park-high", default="", metavar="TQFP,...",
                    help="park these pins HIGH whatever --park says.")
    ap.add_argument("--park-low", default="", metavar="TQFP,...",
                    help="park these pins LOW whatever --park says.")
    ap.add_argument("--park-x", default="", metavar="TQFP,...",
                    help="leave these pins X (see --park float for what X really "
                         "means).")
    ap.add_argument("--sequential", action="store_true",
                    help="read the table as an ordered TRACE rather than a set of "
                         "independent rows: `clk`/`clr` become ordinary driven "
                         "columns, so a clock edge is the transition between two "
                         "rows. The trace MUST return to its starting state — see "
                         "the module docstring.")
    ap.add_argument("--repeat", type=int, default=1, metavar="N",
                    help="emit the whole table N times (default 1). minipro "
                         "plays the list once, so this is how you get repeats: "
                         "N passes over every row, each one re-driven.")
    ap.add_argument("--board-map", default=None,
                    help="the board map, when the .pins has no `board` line "
                         f"(default {BOARD_MAP.name}). A .pins that names its "
                         "board is read through THAT map; a --board-map that "
                         "disagrees is refused.")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()

    map_path = board_map_for(a.pins, a.board_map)
    slots = parse_board(map_path)
    rows = parse_pins(a.pins)
    truth = load_truth(a.truth)
    jtag_attached = a.jtag == "attached"

    # `auto` rows are refused outright, for two independent reasons. The signal
    # has no pin, so there is no vector column to put it in.
    # And every OTHER pin becomes unsafe to park: the fitter puts an auto signal
    # where it likes, so an undeclared pin may be a driven output and driving it
    # would be a short. Neither is fixed by a parking mode.
    auto = [sig for sig, pin, _ in rows if pin is None]
    if auto:
        raise SystemExit(
            f"logicic: {a.pins} has `auto` rows ({', '.join(auto)}).\n"
            f"        An unplaced signal has no DIP pin, so it has no column in "
            f"the vector -- and the fitter may have put it on a pin this test "
            f"would drive, which would be a short. Place every signal.")

    # `test` is driven in BOTH modes: it is a pin the fixture owns outright
    # (PD1, say), not a design input whose meaning depends on the trace being
    # ordered. `clk`/`clr` are the ones that need --sequential.
    driven_roles = ("in", "test", "clk", "clr") if a.sequential else ("in", "test")
    bad_role = [(sig, role) for sig, _, role in rows
                if role not in driven_roles + ("out", "io")]
    if bad_role:
        what = ", ".join(f"{s} ({r})" for s, r in bad_role)
        extra = ("" if a.sequential else
                 "\n        `clk`/`clr` rows need --sequential, which reads the "
                 "table as an ordered trace and drives the clock as a level.")
        raise SystemExit(
            f"logicic: refusing {what}.\n"
            f"        Only {'/'.join(driven_roles)}, `out` and `io` rows can be "
            f"turned into vectors. Refused by name rather than dropped.{extra}")

    by_tqfp = {s.tqfp: s for s in slots.values() if s.tqfp is not None}
    placed, board_clk = [], []
    for sig, tqfp, role in rows:
        if tqfp not in by_tqfp:
            raise SystemExit(f"logicic: {sig} is on TQFP {tqfp}, which the "
                             f"breakout does not bring out to a DIP pin.")
        slot = by_tqfp[tqfp]
        if role == "clk" and slot.kind == "osc":
            board_clk.append((sig, tqfp))     # the board clocks it: no column, stays X
            continue
        why = reserved_reason(slot, jtag_attached)
        if why:
            raise SystemExit(f"logicic: {sig} is on TQFP {tqfp} = DIP {slot.dip}, "
                             f"which is reserved: {why}.")
        placed.append((sig, slot.dip, role))

    # An io pad is a column in BOTH fields (module docstring).
    ins = [(s, d) for s, d, r in placed if r in driven_roles or r == "io"]
    outs = [(s, d) for s, d, r in placed if r in ("out", "io")]
    io_sigs = {s for s, _d, r in placed if r == "io"}
    n_in, n_out = len(truth[0][0]), len(truth[0][1])
    if len(ins) != n_in or len(outs) != n_out:
        raise SystemExit(
            f"logicic: {a.pins} gives {len(ins)} input and {len(outs)} output "
            f"columns (an `io` row counts in both), but {a.truth} has {n_in} "
            f"input and {n_out} output columns.\n"
            f"        The columns are named by the ORDER of the rows in .pins; "
            f"they cannot be matched up if the counts differ."
            + "".join(f"\n        {sig} is clocked by the board oscillator and "
                      f"has no column." for sig, _t in board_clk))
    for i, (ib, ob) in enumerate(truth):
        if len(ib) != n_in or len(ob) != n_out:
            raise SystemExit(f"logicic: {a.truth} row {i} is ragged: {ib} {ob}")
    for j, (sig, _d) in enumerate(outs):
        if all(ob[j] == "x" for _ib, ob in truth):
            raise SystemExit(f"logicic: {sig} is `x` in every row of {a.truth}: "
                             f"it would never be checked.")

    check_io(truth, ins, outs, io_sigs, a.truth)
    if a.repeat < 1:
        raise SystemExit("logicic: --repeat must be at least 1")
    overrides = {}
    for mode, spec in (("high", a.park_high), ("low", a.park_low), ("x", a.park_x)):
        for t in (x.strip() for x in spec.split(",") if x.strip()):
            if not t.isdigit():
                raise SystemExit(f"logicic: --park-{mode}: {t!r} is not a TQFP pin")
            overrides[int(t)] = "float" if mode == "x" else mode
    vectors, idle = build_vectors(slots, ins, outs, truth, a.park, jtag_attached,
                                  overrides)
    vectors = vectors * a.repeat
    name = a.name or a.top.upper()
    out = Path(a.out) if a.out else Path(f"{a.top}.logicic.xml")
    out.write_text(emit(name, vectors, a.voltage))

    def fmt(pairs):
        return " ".join(f"{s}=DIP{d}/TQFP{slots[d].tqfp}" for s, d in pairs)

    print(f"logicic: {a.top} -> {out}  ({len(vectors)} vectors = "
          f"{len(truth)} rows x {a.repeat}, 40 pins, JTAG {a.jtag}"
          f"{', SEQUENTIAL trace' if a.sequential else ''})")
    print(f"  board: {map_path}")
    print(f"  in  : {fmt(ins)}")
    print(f"  out : {fmt(outs)}")
    for sig, tqfp in board_clk:
        print(f"  clk : {sig} from the board oscillator (TQFP {tqfp}), not driven")
    if io_sigs:
        print(f"  io  : {fmt([(s, d) for s, d in ins if s in io_sigs])} "
              f"(driven where the input column is 0/1, checked where it is -)")
    dip_of = {s2.tqfp: d for d, s2 in slots.items()}
    base = sorted(d for d in idle if dip_of.get
                  and d not in {dip_of[t] for t in overrides})
    held = [d for d in base if a.park == "z" and input_only(slots[d])]
    parked = [d for d in base if d not in held]
    print(f"  idle: {len(idle)} pin(s), {len(parked)} at --park {a.park}"
          + (f" (TQFP {', '.join(str(slots[d].tqfp) for d in parked)})" if parked else "")
          + (f"; {len(held)} input-only driven low (TQFP "
             f"{', '.join(str(slots[d].tqfp) for d in held)})" if held else ""))
    for mode in ("high", "low", "float"):
        pins = sorted(t for t, m in overrides.items() if m == mode)
        if pins:
            print(f"        overridden {'X' if mode == 'float' else mode}: "
                  f"TQFP {', '.join(str(t) for t in pins)}")
    print(f"  minipro -p {name} -T --logicic {out}")


if __name__ == "__main__":
    main()
