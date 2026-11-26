#!/usr/bin/env python3
"""Gate for pinsfile.py and the `board <name>` directive. No hardware.

Runs in the CONTAINER: `pinspec.py` validates against prjbureau's
/opt/prjbureau/database.json, which the host does not have.

    docker exec yosys-dev bash -lc 'cd /share && python3 synth/atf15xx/test_pinsfile.py'

What it guards, in the order of how much damage getting it wrong does:

A. ALL THREE CONSUMERS AGREE. `pinspec.py` (device validation), `atf-fit/pack.py`
   (the fitter) and `logicic.py` (TL866) must resolve the same `.pins` to the
   same TQFP pins, and the SAME DESIGN SPELLED TWO WAYS -- once in TQFP numbers,
   once in breakout DIP numbers -- must come out identical in all three. This is
   the check that matters: a consumer that read a line differently would fit a
   design to one pin and test it on another.
B. THE RESOLUTION ORDER. Project-local `<name>-map.txt` beats the tool's
   `boards/`, and an unresolved name is an error that names both places.
C. STRICTNESS. Every line is parsed or refused; there is no skip path. Every
   `.pins` in the repo must parse.
D. THE REFUSALS: a rail, an unknown board pin, a second `board` line, a `board`
   line below a pin row, two signals on one pad however each was spelled.

WHAT NO GATE HERE CAN CHECK: whether the board map is RIGHT. Flip a row and
the design is fitted to the wrong pin and tested on the wrong pin, so everything
below still passes. Check `boards/breakout-map.txt` against the board itself.
"""
import glob
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "synth" / "atf-fit"))

import pinsfile                                              # noqa: E402
import pinspec                                               # noqa: E402
import logicic                                               # noqa: E402
import pack                                                  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else '[XX]'}  {name}" + (f"  {detail}" if detail else ""))
    if not ok:
        fails.append(name)


def refuses(name, fn, want):
    """`fn` must raise, and the message must carry `want`."""
    try:
        fn()
    except BaseException as e:                 # SystemExit included, deliberately
        msg = str(e)
        check(name, want in msg, msg.replace("\n", " ")[:78])
        return
    check(name, False, "did NOT raise")


def board_rows():
    """{dip: tqfp_or_None} re-derived from the map file by four lines of its own.

    DELIBERATELY NOT `pinsfile.parse_board`. A gate that read the map through
    the code under test could not catch a fault in it.
    """
    out = {}
    for line in (REPO / "boards" / "breakout-map.txt").read_text().splitlines():
        f = line.split("#", 1)[0].split()
        if len(f) >= 3 and f[0].isdigit():
            out[int(f[0])] = None if "," in f[1] else int(f[1].rstrip("*"))
    return out


# ---- the design under test, written both ways -------------------------------

SIGNALS = [("A", "in"), ("B", "in"), ("C", "in"),
           ("Y0", "out"), ("Y1", "out"), ("Y2", "out")]
DIPS = [2, 18, 17, 5, 33, 30]          # breakout DIP numbers, arbitrary but real


def write_pair(tmp, dips=None, board_dir=None):
    """Write the same design twice: TQFP numbers, and DIP numbers + `board`."""
    dips = dips or DIPS
    rows = board_rows()
    tq = "\n".join(f"{s} {rows[d]} {r}" for (s, r), d in zip(SIGNALS, dips))
    dp = "board breakout\n" + \
         "\n".join(f"{s} {d} {r}" for (s, r), d in zip(SIGNALS, dips))
    a, b = Path(tmp) / "tq.pins", Path(tmp) / "dp.pins"
    a.write_text(tq + "\n")
    b.write_text(dp + "\n")
    return a, b


def every_consumer(path):
    """Every consumer's answer, normalised to {signal: tqfp}."""
    return {
        "pinspec": {p["signal"]: p["pin"] for p in pinspec.parse(path)[0]},
        "pack":    {s: r["pin"] for s, r in pack.parse_pins(path).items()},
        "logicic": {s: p for s, p, _ in logicic.parse_pins(path)},
    }


def main():
    print("\nA0. the `test` role: a fixture column, NOT a placement")
    with tempfile.TemporaryDirectory() as tmp:
        # `set pd1 on` reserves pin 5 to the fitter, but the test has to drive
        # that pad. So the three consumers disagree about it on purpose, each in
        # a specified way.
        p = _tmp_pins(tmp, "board breakout\n\na 2 in\nPD 10 test\ny 17 out\nset pd1 on\n")
        pins, opts = pinspec.parse(p)
        check("pinspec: parses a `test` row alongside `set pd1 on`",
              opts.get("pd1") == "on" and any(r["role"] == "test" for r in pins))
        dev = pinspec.load_device("/opt/prjbureau/database.json",
                                  "ATF1504AS", "TQFP44")
        try:
            pinspec.validate(pins, opts, dev)
            ok = True
        except SystemExit as e:
            ok, why = False, str(e)
        check("pinspec: `set pd1 on` is not blocked by the `test` row", ok,
              "" if ok else why)
        check("pack: sees the row but never places it",
              pack.parse_pins(p)["PD"]["role"] == "test")
        check("logicic: resolves it to the PD1 pad",
              dict((sg, pn) for sg, pn, _ in logicic.parse_pins(p))["PD"] == 5)

        # A pin attribute on a `test` row would be dropped in silence: no
        # fitter places the row, so nothing would ever apply it. Refused instead.
        # Mutation: delete the `role == "test" and p["attrs"]` refusal in
        # `pinspec.validate`, and this check must fail.
        q = Path(tmp) / "attr.pins"
        q.write_text("a 2 in\nPD 5 test schmitt\ny 42 out\n")
        qpins, qopts = pinspec.parse(q)
        refuses("pinspec: a pin attribute on a `test` row is refused",
                lambda: pinspec.validate(qpins, qopts, dev), "`test` row")

        # `slew=slow` is accepted; any other slew value is refused by name.
        # Mutation: refuse every slew setting in `pinspec.validate`, and the
        # first check fails.
        s1 = Path(tmp) / "slew.pins"
        s1.write_text("a 2 in\ny 42 out slew=slow\n")
        spins, sopts = pinspec.parse(s1)
        try:
            pinspec.validate(spins, sopts, dev)
            ok, why = True, ""
        except SystemExit as e:
            ok, why = False, str(e)
        check("pinspec: `slew=slow` is accepted", ok, why)
        s1.write_text("a 2 in\ny 42 out slew=fast\n")
        fpins, fopts = pinspec.parse(s1)
        refuses("pinspec: any other slew value is refused",
                lambda: pinspec.validate(fpins, fopts, dev), "only slew setting")

    print("\nA. all three consumers, both spellings")
    with tempfile.TemporaryDirectory() as tmp:
        tq, dp = write_pair(tmp)
        want = dict(zip((s for s, _ in SIGNALS),
                        (board_rows()[d] for d in DIPS)))
        a, b = every_consumer(tq), every_consumer(dp)
        for tool in a:
            check(f"{tool}: TQFP spelling resolves as written", a[tool] == want)
            check(f"{tool}: DIP spelling resolves to the same pins", b[tool] == want)
        check("all three agree with each other (TQFP)",
              len({tuple(sorted(v.items())) for v in a.values()}) == 1)
        check("all three agree with each other (DIP)",
              len({tuple(sorted(v.items())) for v in b.values()}) == 1)

        # MUTATION: a board map row moved. Every consumer must move WITH it --
        # a consumer that ignored `board` would not, and that is the silent
        # failure this whole module exists to prevent.
        local = Path(tmp) / "breakout-map.txt"
        rows = (REPO / "boards" / "breakout-map.txt").read_text()
        local.write_text(rows.replace("5               42          IO42",
                                      "5               31          IO31"))
        moved = every_consumer(dp)
        check("MUTATION: a moved map row moves every consumer",
              all(v["Y0"] == 31 for v in moved.values()),
              ", ".join(f"{k}={v['Y0']}" for k, v in moved.items()))
        check("MUTATION: and only that signal moved",
              all({s: p for s, p in v.items() if s != "Y0"}
                  == {s: p for s, p in want.items() if s != "Y0"}
                  for v in moved.values()))

    print("\nB. resolution is project-then-tool")
    with tempfile.TemporaryDirectory() as tmp:
        _, dp = write_pair(tmp)
        check("with no local map, the tool's boards/ is used",
              pinsfile.load(dp).board.path == pinsfile.BOARDS_DIR / "breakout-map.txt")
        (Path(tmp) / "breakout-map.txt").write_text("5  44  IO44\n2  38  IO38\n"
                                                    "18 15  IO15\n17 14  IO14\n"
                                                    "33 30  IO30\n30 25  IO25\n")
        spec = pinsfile.load(dp)
        check("a project-local <name>-map.txt WINS", spec.board.path == Path(tmp) / "breakout-map.txt")
        check("and its numbers are the ones used",
              spec.pins_by_signal()["Y0"] == 44, spec.pins_by_signal())
        refuses("an unknown board names BOTH places it looked",
                lambda: pinsfile.load(_tmp_pins(tmp, "board wibble\nA 2 in\n")),
                "the tool ships")

    print("\nC. strictness -- every line parsed or refused")
    real = sorted(glob.glob(str(REPO / "*" / "*.pins")))
    bad = []
    for p in real:
        try:
            pinsfile.load(p)
        except pinsfile.PinsError as e:
            bad.append(f"{Path(p).name}: {e}")
    check(f"all {len(real)} .pins already in the tree still parse",
          not bad, bad[0] if bad else "")
    with tempfile.TemporaryDirectory() as tmp:
        refuses("a short line is refused, not skipped",
                lambda: pinsfile.load(_tmp_pins(tmp, "A 2 in\nsomething odd\n")),
                "not a pin row")
        refuses("an unknown role is refused",
                lambda: pinsfile.load(_tmp_pins(tmp, "A 2 wibble\n")),
                "role is required")
        refuses("a name where a pin belongs, with no board line",
                lambda: pinsfile.load(_tmp_pins(tmp, "A LED1 in\n")),
                "needs a `board <name>` line")
        refuses("the same signal twice",
                lambda: pinsfile.load(_tmp_pins(tmp, "A 2 in\nA 3 in\n")),
                "already assigned")

    print("\nD. refusals that only a board map can see")
    with tempfile.TemporaryDirectory() as tmp:
        refuses("a rail: DIP 20 is GND",
                lambda: pinsfile.load(_tmp_pins(tmp, "board breakout\nA 20 in\n")),
                "carries no signal")
        refuses("a DIP number the socket does not have",
                lambda: pinsfile.load(_tmp_pins(tmp, "board breakout\nA 41 in\n")),
                "has no pin '41'")
        refuses("a second `board` line",
                lambda: pinsfile.load(_tmp_pins(
                    tmp, "board breakout\nA 2 in\nboard breakout\n")),
                "One file, one board")
        refuses("`board` below a pin row -- the rows above it would be TQFP",
                lambda: pinsfile.load(_tmp_pins(tmp, "A 2 in\nboard breakout\n")),
                "must come before the first pin row")
        # DIP 38 and DIP 39 are the same TQFP pin (the oscillator jumper), so
        # this collision is invisible in the DIP numbers themselves.
        refuses("two signals on one pad, spelled as two different DIP pins",
                lambda: pinsfile.load(_tmp_pins(
                    tmp, "board breakout\nA 38 in\nB 39 in\n")),
                "assigned to both")

    print()
    if fails:
        print(f"FAILED: {len(fails)} check(s): {', '.join(fails)}")
        return 1
    print(f"all checks pass")
    return 0


def _tmp_pins(tmp, text):
    p = Path(tmp) / "x.pins"
    p.write_text(text)
    return p


if __name__ == "__main__":
    sys.exit(main())
