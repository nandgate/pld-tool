#!/usr/bin/env python3
"""Put the fitter's fixture designs (`designs/<name>/`) on the part, expectations
from their RTL.

Two halves, because they run in two places:

    # container: fit, expectations from the RTL, safety checks, optional mutant
    docker exec yosys-dev bash -lc 'cd /share/synth/atf-fit && \\
        python3 fixture_bench.py prepare gate2 dff1 [--mutate "posedge clk=>negedge clk"]'

    # HOST: vectors, power hold, program over JTAG, N runs, then the mutant
    python3 synth/atf-fit/fixture_bench.py run gate2 dff1 [--runs 5]

Everything lands in `build/bench/<name>/`; `bench.json` there is what `run`
reads.

WHAT `prepare` DOES, per design
  * Fits `<name>.sop.json` (or `.words.json`) with `fit.py`, writes `.jed`/`.svf`.
  * Refuses a bitstream that drives a bonded pin the design does not declare:
    the socket parks spare pins low, so that would be contention.
  * Moves a `clk` row off a pin the board reserves. The socket board's DIP 38
    (TQFP 37, GCLK1) is tied to the oscillator, and most fixtures clock from 37,
    so the clock goes to TQFP 35 (DIP 1, GCLK3) -- not 40 (GCLK2), which
    miscounts at the TL866's 3.4 V drive. Derived from the
    board map, not configured: a board whose jumper is cut and whose map says so
    keeps pin 37.
  * COMBINATIONAL (no storage cell in the bitstream): every input row from the
    RTL (`rtl_oracle.rtl_truth`), and the fuses are walked against all of them
    first -- a bitstream that disagrees with its RTL is not worth bench time.
    More than `--sample` rows are sampled, seeded.
  * STATEFUL: a trace with the clock (or `--gate`) as a level. Each step shuts
    the gate, moves the data, then opens the gate, so a latch never sees data
    move while it is open. A `clr` row is asserted for the first and last two
    steps; the last step drives the data to 0. The RTL runs the trace TWICE and
    both passes must agree, because minipro plays the list twice in one powered
    transaction -- the trace has to return to where it started.
  * A register with no reset has no RTL value before its first gate-high row; those cells expect 0, the power-up value, and
    the part tests that. An `x` anywhere later is an error. The count is
    reported.
  * `--mutate "A=>B"` replaces A (exactly once) in the RTL and recomputes the
    expectations over the SAME inputs; `run` then requires the part to fail on
    exactly the output cells that changed. minipro counts one error per
    mismatched PIN, not per row: `goewide`'s `en = A & B` mutant changes 4 rows
    of 4 outputs each and the part reports 16.

WHAT `run` DOES, per design
  * `logicic.py` vectors (`--sequential` for a stateful design), then a
    `powerhold.py` hold in the background while `synth/program/nano.sh`
    programs over JTAG through the Nano. The hold is always waited out, never killed -- killing it desyncs the
    programmer until it is replugged.
  * `--runs` passes of the honest vectors; then, if prepared, the mutant, which
    must fail with exactly the changed cell count; then one more honest pass.
"""

import argparse
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DESIGNS = HERE / "designs"
OUT = HERE / "build" / "bench"
LOGICIC = REPO / "synth" / "atf15xx" / "logicic.py"
POWERHOLD = REPO / "synth" / "atf15xx" / "powerhold.py"
PROGRAM = REPO / "synth" / "program" / "nano.sh"

# Global clock pins in preference order for a clock that has to move. 35 first:
# GCLK2 (40) miscounts at the TL866's drive level.
CLOCK_PINS = (35, 40, 37)


class BenchError(Exception):
    """A design this tool will not put on the part, and why."""


# ---- prepare (container) ---------------------------------------------------

def _board_reserved():
    sys.path.insert(0, str(REPO / "synth" / "atf15xx"))
    import logicic
    slots = logicic.parse_board()
    return {s.tqfp for s in slots.values()
            if logicic.reserved_reason(s, jtag_attached=True)}


def bench_pins(src_text, reserved):
    """The fixture's `.pins` with any `clk` row moved off a reserved pin.
    Returns ``(text, moves)``; `moves` is a list of ``(signal, old, new)``."""
    if re.search(r"^\s*board\s", src_text, re.M):
        raise BenchError("a `board` line: fixtures are written in TQFP numbers")
    used = {int(m.group(1)) for m in
            re.finditer(r"^\s*\S+\s+(\d+)\s+\w+", src_text, re.M)}
    moves = []

    def move(m):
        sig, pin, rest = m.group(1), int(m.group(2)), m.group(3)
        if pin not in reserved:
            return m.group(0)
        free = [p for p in CLOCK_PINS if p not in used and p not in reserved]
        if not free:
            raise BenchError(f"clock {sig} is on reserved TQFP {pin} and no "
                             f"other global clock pin is free")
        used.add(free[0])
        moves.append((sig, pin, free[0]))
        return f"{sig}  {free[0]}{rest}"
    text = re.sub(r"^\s*(\S+)\s+(\d+)(\s+clk\b.*)$", move, src_text, flags=re.M)
    for m in re.finditer(r"^\s*(\S+)\s+(\d+)\s+(\w+)", text, re.M):
        if int(m.group(2)) in reserved:
            raise BenchError(f"{m.group(1)} ({m.group(3)}) is on TQFP "
                             f"{m.group(2)}, which the board reserves")
    return text, moves


def stimulus(driven, gate, clr, steps, rng):
    """Rows over `driven` (`.pins` order): shut, move data, open, per step."""
    data = [s for s in driven if s not in (gate, clr)]
    rows = []

    def row(g, v, c):
        vals = {**v, gate: g}
        if clr:
            vals[clr] = c
        rows.append("".join(str(vals[s]) for s in driven))
    zero = {s: 0 for s in data}
    prev = zero
    for k in range(steps):
        v = zero if k == steps - 1 else {s: rng.randint(0, 1) for s in data}
        c = 0 if (k < 2 or k >= steps - 2) else 1
        row(0, prev, c)                    # shut, data still where it was
        row(0, v, c)                       # move the data with the gate shut
        row(1, v, c)                       # open (the rising edge)
        prev = v
    return rows


def stateful_expectations(vfile, top, driven, outs, gate, rows):
    """The RTL over `rows`, run twice; option B on the first pass. Returns
    ``(expectations, assumed_cells)``."""
    from rtl_oracle import rtl_sequence
    got = rtl_sequence(vfile, top, driven, outs, rows + rows)
    p1, p2 = got[:len(rows)], got[len(rows):]
    gi = driven.index(gate)
    first_open = next((i for i, r in enumerate(rows) if r[gi] == "1"), len(rows))
    assumed = 0
    for i, g in enumerate(p1):
        if "x" in g:
            if i >= first_open:
                raise BenchError(f"the RTL leaves an output at x at row {i}, "
                                 f"after the first gate-high row {first_open}")
            assumed += g.count("x")
            p1[i] = g.replace("x", "0")
    if any("x" in g for g in p2):
        raise BenchError("the RTL leaves an output at x in the second pass")
    if p1 != p2:
        bad = [i for i, (a, b) in enumerate(zip(p1, p2)) if a != b]
        raise BenchError(f"the trace does not return to its start state: "
                         f"{len(bad)} rows differ between passes (first {bad[:3]})")
    return p1, assumed


def _driven_undeclared(dev, fuses, outs_tqfp):
    from model import extract_field
    pm = dev._d["pins"][dev.package]
    drv = set()
    for r in dev._d["macrocells"].values():
        pad = r.get("pad")
        if pad in pm and isinstance(r.get("oe_mux"), dict) and \
                dev.value_name(r["oe_mux"], extract_field(fuses, r["oe_mux"])) != "GND":
            drv.add(int(pm[pad]))
    return sorted(drv - set(outs_tqfp))


def prepare(name, sample=4096, steps=60, seed=34, gate=None, mutate=None, out=OUT):
    sys.path.insert(0, str(HERE))
    sys.path.insert(0, str(REPO / "synth" / "atf15xx"))
    import jesd
    from model import Device
    from verify import _is_registered
    from jedwalk import walk
    from logicic import parse_pins
    from rtl_oracle import rtl_truth, rtl_sequence

    d = DESIGNS / name
    o = Path(out) / name
    o.mkdir(parents=True, exist_ok=True)
    text, moves = bench_pins((d / f"{name}.pins").read_text(), _board_reserved())
    pins = o / f"{name}.pins"
    pins.write_text(text)
    rows = parse_pins(str(pins))
    roles = {r for _, _, r in rows}
    if roles - {"in", "out", "clk", "clr"}:
        raise BenchError(f"roles {sorted(roles - {'in', 'out', 'clk', 'clr'})}: "
                         f"the socket cannot run an `io` pad")
    driven = [s for s, _, r in rows if r in ("in", "clk", "clr")]
    outs = [s for s, _, r in rows if r == "out"]
    clks = [s for s, _, r in rows if r == "clk"]
    clrs = [s for s, _, r in rows if r == "clr"]
    if len(clks) > 1 or len(clrs) > 1:
        raise BenchError("more than one clock or clear: one gate per trace")

    net = d / f"{name}.sop.json"
    if not net.exists():
        net = d / f"{name}.words.json"
    jed, svf = o / f"{name}.jed", o / f"{name}.svf"
    r = subprocess.run([sys.executable, str(HERE / "fit.py"), str(net), str(pins),
                        "-o", str(jed)], capture_output=True, text=True)
    if r.returncode:
        raise BenchError(f"fit.py failed:\n{r.stderr[-400:]}")
    subprocess.run(["pb", "fuseconv", "-d", "ATF1504AS", str(jed), str(svf)],
                   check=True, capture_output=True)

    dev = Device("ATF1504AS")
    fuses = jesd.read_jed(jed.read_bytes())[0]
    extra = _driven_undeclared(dev, fuses, [p for _, p, r in rows if r == "out"])
    if extra:
        raise BenchError(f"the bitstream drives TQFP {extra}, which the design "
                         f"does not declare -- contention with the parked pins")
    stateful = any(_is_registered(dev, fuses, mc) for mc in dev._d["macrocells"])

    vfile = d / f"{name}.v"
    src = vfile.read_text()
    meta = {"name": name, "stateful": stateful, "moves": moves, "driven": driven,
            "outs": outs}
    if not stateful:
        truth = rtl_truth(vfile, name, driven, outs)
        ins = [(s, p) for s, p, r in rows if r == "in"]
        opins = [(s, p) for s, p, r in rows if r == "out"]
        bad = walk(dev, fuses, ins, opins, truth)[0]
        if bad:
            raise BenchError(f"the fuses disagree with the RTL on {len(bad)} of "
                             f"{len(truth)} rows (first {bad[0]}) -- not bench-worthy")
        meta["rows_total"] = len(truth)
        if len(truth) > sample:
            truth = random.Random(seed).sample(truth, sample)
        inputs, want = [i for i, _ in truth], [e for _, e in truth]
        meta["assumed_powerup_cells"] = 0
    else:
        g = gate or (clks[0] if clks else None)
        if g is None:
            raise BenchError("a storage cell and no `clk` row: name the gate "
                             "with --gate")
        inputs = stimulus(driven, g, clrs[0] if clrs else None, steps,
                          random.Random(seed))
        want, assumed = stateful_expectations(vfile, name, driven, outs, g, inputs)
        meta.update(gate=g, assumed_powerup_cells=assumed)
    meta["rows"] = len(inputs)
    hdr = (f"# {','.join(driven)}  {','.join(outs)}   from {name}.v"
           f"{'; trace' if stateful else ''}\n")
    (o / f"{name}.truth").write_text(hdr + "".join(f"{i} {e}\n" for i, e in zip(inputs, want)))

    meta["mutant"] = None
    if mutate:
        a, sep, b = mutate.partition("=>")
        if not sep or src.count(a) != 1:
            raise BenchError(f"--mutate {mutate!r}: need `A=>B` with A in "
                             f"{name}.v exactly once (found {src.count(a)})")
        mv = o / f"{name}.mutant.v"
        mv.write_text(src.replace(a, b))
        if stateful:
            mwant = [g.replace("x", "0") for g in
                     rtl_sequence(mv, name, driven, outs, inputs)]
        else:
            table = dict(rtl_truth(mv, name, driven, outs, drop_x=False))
            mwant = [table[i] for i in inputs]
        changed = sum(a != b for a, b in zip(want, mwant))
        cells = sum(x != y for a, b in zip(want, mwant) for x, y in zip(a, b))
        if not changed:
            raise BenchError(f"--mutate {mutate!r} changes no row of this stimulus")
        (o / f"{name}_mut.truth").write_text(
            hdr.rstrip("\n") + f"   MUTANT {a!r} -> {b!r}\n"
            + "".join(f"{i} {e}\n" for i, e in zip(inputs, mwant)))
        meta["mutant"] = {"change": [a, b], "rows_changed": changed,
                          "cells_changed": cells}
    (o / "bench.json").write_text(json.dumps(meta, indent=1) + "\n")
    return meta


# ---- run (host) ------------------------------------------------------------

def parse_result(text):
    """minipro's verdict: ``(passed, errors)``; ``errors`` is None on a pass and
    on output that carries no verdict at all (``passed`` is then None too)."""
    if "Logic test successful" in text:
        return True, None
    m = re.search(r"Logic test failed: (\d+) errors", text)
    if m:
        return False, int(m.group(1))
    return None, None


def _minipro(part, xml):
    r = subprocess.run(["minipro", "-p", part, "-T", "--logicic", str(xml)],
                       capture_output=True, text=True)
    return parse_result(r.stdout + r.stderr), r.stdout + r.stderr


def _program(o, name, hold_seconds):
    hold = o / "hold.xml"
    subprocess.run([sys.executable, str(POWERHOLD), "--seconds", str(hold_seconds),
                    "--name", "HOLD", "--pins", str(o / f"{name}.pins"),
                    "-o", str(hold)], check=True, capture_output=True)
    with open(o / "hold.log", "w") as log:
        h = subprocess.Popen(["minipro", "-p", "HOLD", "-T", "--logicic", str(hold)],
                             stdout=log, stderr=subprocess.STDOUT)
        try:
            time.sleep(3)                  # let the hold raise Vcc first
            p = subprocess.run([str(PROGRAM), "program", str(o / f"{name}.svf")],
                               capture_output=True, text=True)
            (o / "program.log").write_text(p.stdout + p.stderr)
        finally:
            h.wait()                       # NEVER kill the hold
    return p.returncode == 0 and "Programming OK" in p.stdout


def run(name, runs=5, program=True, hold_seconds=120, out=OUT):
    o = Path(out) / name
    meta = json.loads((o / "bench.json").read_text())
    part = name.upper()
    seq = ["--sequential"] if meta["stateful"] else []
    for tag in ("", "_mut") if meta["mutant"] else ("",):
        subprocess.run([sys.executable, str(LOGICIC), str(o / f"{name}.pins"),
                        str(o / f"{name}{tag}.truth"), "--top", name, *seq,
                        "-o", str(o / f"{name}{tag}.logicic.xml")],
                       check=True, capture_output=True)
    if program and not _program(o, name, hold_seconds):
        return False, f"programming failed (see {o / 'program.log'})"
    passes = 0
    for k in range(runs):
        (ok, _), log = _minipro(part, o / f"{name}.logicic.xml")
        (o / f"test{k + 1}.log").write_text(log)
        passes += ok is True
    lines = [f"{passes}/{runs} runs pass, {meta['rows']} rows"
             + (f" ({meta['assumed_powerup_cells']} power-up-0 cells)"
                if meta.get("assumed_powerup_cells") else "")]
    good = passes == runs
    if meta["mutant"]:
        want = meta["mutant"]["cells_changed"]
        (ok, errors), log = _minipro(part, o / f"{name}_mut.logicic.xml")
        (o / "mutant.log").write_text(log)
        caught = ok is False and errors == want
        (ctl, _), log = _minipro(part, o / f"{name}.logicic.xml")
        (o / "control.log").write_text(log)
        good &= caught and ctl is True
        lines.append(f"mutant {meta['mutant']['change'][0]!r} -> "
                     f"{meta['mutant']['change'][1]!r}: "
                     f"{errors if errors is not None else 'no'} errors, {want} expected "
                     f"-> {'CAUGHT' if caught else 'NOT CAUGHT'}; control "
                     f"{'passes' if ctl else 'FAILS'}")
    return good, "; ".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="container: fit + expectations")
    p.add_argument("names", nargs="+")
    p.add_argument("--sample", type=int, default=4096)
    p.add_argument("--steps", type=int, default=60)
    p.add_argument("--seed", type=int, default=34)
    p.add_argument("--gate", help="the input that gates storage, when it is not a `clk` row")
    p.add_argument("--mutate", help='RTL mutation "A=>B" (one design at a time)')
    r = sub.add_parser("run", help="HOST: program + test on the part")
    r.add_argument("names", nargs="+")
    r.add_argument("--runs", type=int, default=5)
    r.add_argument("--no-program", action="store_true",
                   help="test whatever the part already holds")
    a = ap.parse_args(argv)

    failed = 0
    for n in a.names:
        try:
            if a.cmd == "prepare":
                if a.mutate and len(a.names) > 1:
                    raise BenchError("--mutate applies to one design at a time")
                m = prepare(n, a.sample, a.steps, a.seed, a.gate, a.mutate)
                print(f"{n:10} {'stateful' if m['stateful'] else 'combinational'}, "
                      f"{m['rows']} rows"
                      + (f" of {m['rows_total']}" if m.get("rows_total", m["rows"]) != m["rows"] else "")
                      + (f", clock moved {m['moves']}" if m["moves"] else "")
                      + (f", {m['assumed_powerup_cells']} power-up-0 cells"
                         if m.get("assumed_powerup_cells") else "")
                      + (f", mutant changes {m['mutant']['cells_changed']} output "
                         f"cells in {m['mutant']['rows_changed']} rows"
                         if m["mutant"] else ""))
            else:
                ok, msg = run(n, a.runs, not a.no_program)
                failed += not ok
                print(f"{n:10} {'PASS' if ok else 'FAIL'}  {msg}")
        except BenchError as e:
            failed += 1
            print(f"{n:10} REFUSED  {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
