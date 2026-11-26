#!/usr/bin/env python3
"""Gate for logicic.py. Runs on the HOST, needs no hardware and no container.

    python3 synth/atf15xx/test_logicic.py

What it guards, in the order of how much damage getting it wrong does:

A. THE POWER ROWS. A wrong `G`/`V` token mispowers a real part in the socket.
   Checked against `boards/breakout-map.txt` itself, not a list restated here.
B. THE RESERVED ROWS. The oscillator is an active driver and the JTAG pins are
   held by the cable; driving either is contention. Both must be `X`, and a
   design that lands a signal on one must be REFUSED, not quietly dropped.
C. THE ROUND TRIP. Decode the emitted vectors back into a truth table and
   compare against the file they came from -- that is the one check that would
   catch a transposed pin, which is the error this whole DIP/TQFP translation
   exists to make possible.
D. The refusals: `auto` rows, roles a truth table cannot express, and a `.pins`
   whose column count disagrees with the table.
E. `io` PADS: a pad driven on one row and checked on the next gets
   a drive token then an expect token; and the traces that could make the tester
   and the CPLD drive a pad at once -- no released row between, either way round
   or across the wrap -- are refused by name, as is a pad driven AND checked, or
   neither, and `-` in a column that is not an io pad.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GEN = HERE / "logicic.py"
DRIVETEST = REPO / "tests" / "drivetest"

fails = []


def check(name, cond, detail=""):
    print(f"{'ok  ' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")
    if not cond:
        fails.append(name)


def run(args, expect_ok=True):
    p = subprocess.run([sys.executable, str(GEN)] + args,
                       capture_output=True, text=True)
    if expect_ok and p.returncode != 0:
        raise SystemExit(f"generator failed unexpectedly:\n{p.stderr}")
    return p


def p_named(pr):
    """A refusal is a NAMED diagnostic, never a traceback (see truth_case)."""
    return pr.stderr.startswith("logicic:") and "Traceback" not in pr.stderr


def vectors_of(path):
    import re
    return [v.split() for v in
            re.findall(r'<vector id="\d+"> (.*?) </vector>', Path(path).read_text())]


def board():
    """{dip: (tqfp_or_None, label)} straight from the board map file.

    DELIBERATELY ITS OWN PARSER. A gate that read the map through
    `pinsfile.parse_board` -- the same code the subject uses -- could not catch a
    fault in it. Four lines of re-derivation is the price of independence.
    """
    slots = {}
    for line in (REPO / "boards" / "breakout-map.txt").read_text().splitlines():
        f = line.split("#", 1)[0].split()
        if len(f) >= 3 and f[0].isdigit():
            tqfp = None if "," in f[1] else int(f[1].rstrip("*"))
            slots[int(f[0])] = (tqfp, f[2])
    return slots


def main():
    tmp = Path(tempfile.mkdtemp())
    slots = board()
    out = tmp / "drivetest.xml"
    run([str(DRIVETEST / "drivetest.pins"), str(DRIVETEST / "build/drivetest.truth"),
         "--top", "drivetest", "-o", str(out)])
    vecs = vectors_of(out)
    check("emits one vector per truth row", len(vecs) == 4, f"{len(vecs)}")
    check("every vector is 40 tokens", all(len(v) == 40 for v in vecs))

    # A. power
    gnd = sorted(d for d, (_, lab) in slots.items() if lab == "GND")
    vcc = sorted(d for d, (_, lab) in slots.items() if lab == "VCC")
    check("GND pins carry G", all(v[d - 1] == "G" for v in vecs for d in gnd),
          f"DIP {gnd}")
    check("VCC pins carry V", all(v[d - 1] == "V" for v in vecs for d in vcc),
          f"DIP {vcc}")
    check("no other pin carries G or V",
          all(v[d - 1] not in ("G", "V") for v in vecs
              for d in range(1, 41) if d not in gnd + vcc))

    # B. reserved
    osc_tqfp = {t for t, lab in slots.values() if lab == "OSC"}
    osc = sorted(d for d, (t, _) in slots.items() if t in osc_tqfp)
    jtag = sorted(d for d, (_, lab) in slots.items()
                  if any(j in lab for j in ("TDI", "TMS", "TDO", "TCK")))
    check("oscillator and its jumpered pin are X",
          all(v[d - 1] == "X" for v in vecs for d in osc), f"DIP {osc}")
    check("JTAG pins are X while the cable is attached",
          all(v[d - 1] == "X" for v in vecs for d in jtag), f"DIP {jtag}")
    det = tmp / "detached.xml"
    run([str(DRIVETEST / "drivetest.pins"), str(DRIVETEST / "build/drivetest.truth"),
         "--top", "drivetest", "--jtag", "detached", "-o", str(det)])
    check("--jtag detached parks them like any other I/O",
          all(v[d - 1] == "0" for v in vectors_of(det) for d in jtag))

    # C. round trip: decode the vectors back into the truth table
    text = (DRIVETEST / "drivetest.pins").read_text()
    fields = [l.split("#")[0].split() for l in text.splitlines()]
    rows = [(f[0], int(f[1]), f[2]) for f in fields if len(f) >= 3]
    # STILL ITS OWN PARSER, deliberately -- a gate that resolved the pins
    # through `pinsfile` could not catch a fault in it. It only has to know the
    # one thing the directive changes: with `board <name>` the number in the
    # file IS the DIP pin, without it the number is TQFP and needs the map.
    boarded = any(f[:1] == ["board"] for f in fields)
    dip_of = {t: d for d, (t, _) in slots.items() if t is not None}

    def dip(pin):
        if boarded:
            return pin
        if pin not in dip_of:
            check("round trip: every pin is on the breakout", False, f"TQFP {pin}")
            return 1
        return dip_of[pin]

    ins = [dip(p) for _, p, r in rows if r == "in"]
    outs = [dip(p) for _, p, r in rows if r == "out"]
    decoded = []
    for v in vecs:
        decoded.append(("".join(v[d - 1] for d in ins),
                        "".join("1" if v[d - 1] == "H" else "0" for d in outs)))
    truth = [tuple(l.split()) for l in
             (DRIVETEST / "build/drivetest.truth").read_text().splitlines()
             if l.strip() and not l.startswith("#")]
    check("vectors decode back to the truth table", decoded == truth,
          "" if decoded == truth else f"{decoded} != {truth}")

    # D. refusals
    def refuses(what, pins_text, extra=()):
        f = tmp / "x.pins"
        f.write_text(pins_text)
        p = run([str(f), str(DRIVETEST / "build/drivetest.truth"),
                 "--top", "x", "-o", str(tmp / "x.xml")] + list(extra),
                expect_ok=False)
        check(f"refuses {what}", p.returncode != 0,
              p.stderr.splitlines()[0] if p.returncode else "IT DID NOT")

    # D0. the truth table's own characters: each is validated, so a character
    # nobody meant never becomes an expectation.
    def truth_case(what, text, expect_ok, extra=()):
        t = tmp / "t.truth"
        t.write_text(text)
        p = run([str(DRIVETEST / "drivetest.pins"), str(t),
                 "--top", "drivetest", "-o", str(tmp / "t.xml")] + list(extra),
                expect_ok=False)
        if expect_ok:
            ok = p.returncode == 0
            detail = p.stderr.splitlines()[0] if not ok and p.stderr else ""
        else:
            # A crash is not a refusal: without the validation, the character
            # would reach the token table and raise KeyError, which also exits
            # non-zero. Demand the named diagnostic.
            named = p.stderr.startswith("logicic:") and "Traceback" not in p.stderr
            ok = p.returncode != 0 and named
            detail = (p.stderr.splitlines()[0] if p.stderr else "IT DID NOT")
            if p.returncode != 0 and not named:
                detail = "CRASHED instead of refusing: " + detail
        check(f"{'accepts' if expect_ok else 'refuses'} {what}", ok, detail)
        return p

    good = "00 000000\n01 010101\n"
    truth_case("a clean truth table", good, True)
    truth_case("an `x` in an input column", "0x 000000\n", False)
    truth_case("a `z` in an INPUT column", "0z 000000\n", False)
    truth_case("junk in an output column", "00 0000q0\n", False)
    truth_case("an `x` in an output column, checked on another row",
               "00 0000x0\n00 000000\n", True)
    p = run([str(DRIVETEST / "drivetest.pins"), str(tmp / "no-such.truth"),
             "--top", "drivetest", "-o", str(tmp / "t.xml")], expect_ok=False)
    check("refuses a missing truth table by name", p.returncode != 0 and p_named(p),
          p.stderr.splitlines()[-1] if p.stderr else "IT DID NOT")

    # ...and `z` in an OUTPUT column is a real hi-Z expectation, not a 0.
    truth_case("a `z` in an output column", "00 00z000\n", True)
    zv = vectors_of(tmp / "t.xml")
    y2_dip = 30                       # Y2 in drivetest.pins, `board breakout`
    check("a `z` output becomes a Z token, not L",
          len(zv) == 1 and zv[0][y2_dip - 1] == "Z",
          zv[0][y2_dip - 1] if zv else "no vectors")
    check("the other outputs of that row are still L",
          len(zv) == 1 and [zv[0][d - 1] for d in (5, 17, 33, 6, 29)]
          == ["L"] * 5)

    # D0b. the `test` role: a fixture column that is NOT a placement
    #
    # With `set pd1 on`, pin 5 is reserved to the fitter, yet the test has to
    # drive it. So a `test` row gets a driven column here, in `.pins` file order.
    tst_pins = tmp / "tst.pins"
    tst_pins.write_text("board breakout\n\na 2 in\nPD 10 test\ny 17 out\nset pd1 on\n")
    tst_truth = tmp / "tst.truth"
    tst_truth.write_text("00 0\n10 1\n11 1\n")
    pr = run([str(tst_pins), str(tst_truth), "--top", "tst", "--sequential",
              "-o", str(tmp / "tst.xml")], expect_ok=False)
    check("a `test` row is accepted as a driven column", pr.returncode == 0,
          pr.stderr.splitlines()[0] if pr.returncode else "")
    if pr.returncode == 0:
        tv = vectors_of(tmp / "tst.xml")
        check("the `test` pin is DRIVEN every vector, never X",
              all(v[10 - 1] in ("0", "1") for v in tv),
              " ".join(v[10 - 1] for v in tv))
        check("the `test` column follows the truth table, not the row index",
              [v[10 - 1] for v in tv] == ["0", "0", "1"],
              " ".join(v[10 - 1] for v in tv))
        check("the design's own input still lands on its own pin",
              [v[2 - 1] for v in tv] == ["0", "1", "1"])
        check("the output column is unaffected by the test row",
              [v[17 - 1] for v in tv] == ["L", "H", "H"])
    # column counting must include it: a .pins with the test row but a truth
    # table one column short has to be refused, not silently mis-aligned.
    short = tmp / "short.truth"
    short.write_text("0 0\n1 1\n")
    pr = run([str(tst_pins), str(short), "--top", "tst", "--sequential",
              "-o", str(tmp / "s.xml")], expect_ok=False)
    check("a truth table missing the `test` column is refused",
          pr.returncode != 0 and p_named(pr),
          pr.stderr.splitlines()[0] if pr.stderr else "IT DID NOT")

    base = "A 38 in\nB 2 in\n" + "".join(
        f"Y{i} {p} out\n" for i, p in enumerate([42, 14, 25, 30, 43, 23]))
    refuses("a signal on a JTAG pin", base.replace("Y0 42 out", "Y0 1 out"))
    refuses("a signal on the oscillator's pin", base.replace("Y0 42 out", "Y0 37 out"))
    refuses("a clk row without --sequential", base + "CLK 40 clk\n")
    refuses("a clr row without --sequential", base + "RSTn 39 clr\n")

    # E. io pads. P is a column in both fields: input field `A P`, output `P Q`.
    io_pins = tmp / "io.pins"
    io_pins.write_text("A 2 in\nP 42 io\nQ 44 out\n")
    by_tqfp = {t: d for d, (t, _) in slots.items() if t is not None}
    dA, dP, dQ = by_tqfp[2], by_tqfp[42], by_tqfp[44]

    def io_case(what, text, expect_ok):
        t = tmp / "io.truth"
        t.write_text(text)
        pr = run([str(io_pins), str(t), "--top", "io", "-o", str(tmp / "io.xml")],
                 expect_ok=False)
        if expect_ok:
            check(f"io: accepts {what}", pr.returncode == 0,
                  pr.stderr.splitlines()[-1] if pr.returncode else "")
        else:
            check(f"io: refuses {what}", pr.returncode != 0 and p_named(pr),
                  pr.stderr.splitlines()[0] if pr.stderr else "IT DID NOT")
        return pr

    # tester drives P=1 / released / CPLD drives P=1 / released (wraps safely)
    if io_case("drive, release, check, release", "01 -0\n0- z0\n1- 11\n1- z1\n",
               True).returncode == 0:
        iv = vectors_of(tmp / "io.xml")
        check("io: the pad is DRIVEN where its input column is 0/1, CHECKED where -",
              [v[dP - 1] for v in iv] == ["1", "Z", "H", "Z"],
              str([v[dP - 1] for v in iv]))
        check("io: the plain input and output columns are unaffected",
              [v[dA - 1] for v in iv] == ["0", "0", "1", "1"]
              and [v[dQ - 1] for v in iv] == ["L", "L", "H", "H"])
    io_case("a pad both driven and checked", "01 10\n0- z0\n", False)
    io_case("a pad neither driven nor checked", "0- -0\n0- z0\n", False)
    io_case("tester-driven straight to CPLD-driven", "01 -0\n0- 10\n0- z0\n", False)
    io_case("CPLD-driven straight to tester-driven", "0- 10\n01 -0\n0- z0\n", False)
    io_case("the same across the wrap, last row to first",
            "01 -0\n0- z0\n0- 10\n", False)
    io_case("`-` in a column that is not an io pad", "-1 -0\n0- z0\n", False)
    io_case("`-` in an output column that is not an io pad", "01 --\n0- z0\n", False)
    iob = REPO / "tests" / "iobus"
    pr = run([str(iob / "iobus.pins"), str(iob / "build" / "iobus.truth"), "--top",
              "iobus", "--sequential", "-o", str(tmp / "iobus.xml")], expect_ok=False)
    check("io: tests/iobus's own trace is accepted", pr.returncode == 0,
          pr.stderr.splitlines()[-1] if pr.returncode else "")

    # --sequential: clk/clr become ordinary DRIVEN columns, so the truth table
    # gains two input columns and the clock pin must carry 0/1, never X.
    seq_pins = tmp / "seq.pins"
    seq_pins.write_text("CLK 40 clk\nRSTn 39 clr\nD 38 in\nQ 44 out\n")
    seq_truth = tmp / "seq.truth"
    seq_truth.write_text("# CLK RSTn D  Q\n000 0\n010 0\n110 0\n111 0\n011 1\n"
                         "000 0\n")
    seq_out = tmp / "seq.xml"
    pr = run([str(seq_pins), str(seq_truth), "--top", "seq", "--sequential",
              "-o", str(seq_out)], expect_ok=False)
    check("--sequential accepts clk and clr rows", pr.returncode == 0,
          "" if pr.returncode == 0 else pr.stderr.splitlines()[-1])
    if pr.returncode == 0:
        sv = vectors_of(seq_out)
        dip40 = [d for d, (t, _) in slots.items() if t == 40][0]
        dip39 = [d for d, (t, _) in slots.items() if t == 39][0]
        check("the clock pin is DRIVEN every vector, never X",
              all(v[dip40 - 1] in ("0", "1") for v in sv), f"DIP {dip40}")
        check("the clock column follows the trace, not the row index",
              [v[dip40 - 1] for v in sv] == ["0", "0", "1", "1", "0", "0"])
        check("the clear pin is driven too",
              all(v[dip39 - 1] in ("0", "1") for v in sv), f"DIP {dip39}")

    # A clock on the board oscillator (TQFP 37): the board clocks the design, so
    # the trace has no column for it and the pin is never driven. `x` outputs
    # are left unchecked.
    def dip_of(tqfp):
        return [d for d, (t, _) in slots.items() if t == tqfp][0]

    def osc_case(pins_text, truth_text, sequential=True):
        f, t = tmp / "osc.pins", tmp / "osc.truth"
        f.write_text(pins_text)
        t.write_text(truth_text)
        return run([str(f), str(t), "--top", "osc", "-o", str(tmp / "osc.xml")]
                   + (["--sequential"] if sequential else []), expect_ok=False)

    osc_pins = "CLK 37 clk\nRST 42 in\nQ 44 out\nP 43 out\n"
    pr = osc_case(osc_pins, "# RST  Q P\n1 01\n0 x1\n1 01\n")
    check("--sequential accepts a clk on the board oscillator, with no column",
          pr.returncode == 0, "" if pr.returncode == 0 else pr.stderr.splitlines()[-1])
    if pr.returncode == 0:
        ov = vectors_of(tmp / "osc.xml")
        osc37 = sorted(d for d, (t, _) in slots.items() if t == 37)
        check("the oscillator pins stay X in every vector",
              all(v[d - 1] == "X" for v in ov for d in osc37), f"DIP {osc37}")
        check("the input column follows the trace",
              [v[dip_of(42) - 1] for v in ov] == ["1", "0", "1"])
        check("an `x` output is X (not checked); the rest are H/L",
              [v[dip_of(44) - 1] for v in ov] == ["L", "X", "L"]
              and [v[dip_of(43) - 1] for v in ov] == ["H", "H", "H"])
    pr = osc_case(osc_pins, "11 01\n00 x1\n")
    check("a trace with a column for the board clock is refused, naming it",
          pr.returncode != 0 and p_named(pr) and "board oscillator" in pr.stderr)
    pr = osc_case("D 37 in\nQ 44 out\n", "0 0\n1 1\n")
    check("an `in` row on the oscillator is still refused",
          pr.returncode != 0 and p_named(pr) and "oscillator" in pr.stderr)
    pr = osc_case(osc_pins, "1 01\n0 x1\n", sequential=False)
    check("a clk on the oscillator still needs --sequential",
          pr.returncode != 0 and p_named(pr) and "--sequential" in pr.stderr)
    pr = osc_case(osc_pins, "1 x1\n0 x1\n")
    check("an output that is `x` in every row is refused, naming it",
          pr.returncode != 0 and p_named(pr) and "Q is `x` in every row" in pr.stderr)

    refuses("an `auto` row", base + "Z auto out\n")
    refuses("an `auto` row under every parking mode",
            base + "Z auto out\n", ("--park", "float"))
    refuses("a .pins whose column count disagrees", base + "G 12 in\n")

    # The parking modes themselves: what an unused board pin gets.
    for mode, tok in (("low", "0"), ("high", "1"), ("float", "X")):
        f = tmp / f"park_{mode}.xml"
        run([str(DRIVETEST / "drivetest.pins"),
             str(DRIVETEST / "build/drivetest.truth"), "--top", "drivetest",
             "--park", mode, "-o", str(f)])
        used = set(ins) | set(outs)
        spare = [d for d, (t, lab) in slots.items()
                 if t is not None and d not in used and d not in osc + jtag]
        check(f"--park {mode} drives spare pins {tok!r}",
              all(v[d - 1] == tok for v in vectors_of(f) for d in spare),
              f"{len(spare)} pin(s)")

    # --park z: EXPECT every spare I/O pad to float; a spare input-only pad
    # (`IN<n>` in the map: no macrocell, cannot drive) stays driven low; and
    # nothing else differs from --park low.
    fz = tmp / "park_z.xml"
    run([str(DRIVETEST / "drivetest.pins"),
         str(DRIVETEST / "build/drivetest.truth"), "--top", "drivetest",
         "--park", "z", "-o", str(fz)])
    used = set(ins) | set(outs)
    spare = [d for d, (t, lab) in slots.items()
             if t is not None and d not in used and d not in osc + jtag]
    io_spare = [d for d in spare if not slots[d][1].startswith("IN")]
    in_spare = [d for d in spare if slots[d][1].startswith("IN")]
    vz, vl = vectors_of(fz), vectors_of(tmp / "park_low.xml")
    check("--park z expects Z on every spare I/O pad",
          bool(io_spare) and all(v[d - 1] == "Z" for v in vz for d in io_spare),
          f"{len(io_spare)} pad(s)")
    check("--park z still drives every spare input-only pad low",
          bool(in_spare) and all(v[d - 1] == "0" for v in vz for d in in_spare),
          f"{len(in_spare)} pad(s): DIP {in_spare}")
    check("--park z changes nothing but the spare I/O pads",
          len(vz) == len(vl) and all(
              a[i] == b[i] for a, b in zip(vz, vl) for i in range(len(a))
              if i + 1 not in io_spare))

    # --- per-pin park overrides -------------------------------------------
    # The park level is a measurement variable (CLAUDE.md). A silently ignored
    # override would report one electrical condition while the part saw
    # another.
    tqfp_to_dip = {t: d for d, (t, _) in slots.items() if t is not None}
    f = tmp / "override.xml"
    run([str(DRIVETEST / "drivetest.pins"),
         str(DRIVETEST / "build/drivetest.truth"), "--top", "drivetest",
         "--park", "low", "--park-high", "44,5", "--park-x", "31,33",
         "-o", str(f)])
    v = vectors_of(f)
    for want, pins in (("1", (44, 5)), ("X", (31, 33))):
        check(f"--park-high/--park-x put {want!r} on TQFP {pins}",
              all(row[tqfp_to_dip[t] - 1] == want for row in v for t in pins))
    others = [d for d, (t, lab) in slots.items()
              if t is not None and d not in set(ins) | set(outs)
              and d not in osc + jtag and t not in (44, 5, 31, 33)]
    check("--park low still holds every pin NOT overridden",
          all(row[d - 1] == "0" for row in v for d in others),
          f"{len(others)} pin(s)")
    for bad, why in ((["--park-high", "42"], "a pin carrying a design signal"),
                     (["--park-high", "37"], "the board oscillator's pin"),
                     (["--park-high", "1"], "a JTAG pin while the cable is on"),
                     (["--park-high", "99"], "a pin not on the breakout"),
                     (["--park-x", "nine"], "a non-numeric pin")):
        pr = run([str(DRIVETEST / "drivetest.pins"),
                  str(DRIVETEST / "build/drivetest.truth"), "--top", "drivetest",
                  "-o", str(tmp / "no.xml")] + bad, expect_ok=False)
        check(f"refused: {why}", pr.returncode != 0,
              (pr.stderr or pr.stdout).strip().splitlines()[-1][:72] if pr.returncode else "ACCEPTED")

    # --- powerhold ---------------------------------------------------------
    # A wrong G/V here mispowers the part, so it is derived from the board map
    # and checked against the board map -- never restated.
    hold = tmp / "hold.xml"
    pr = subprocess.run([sys.executable, str(HERE / "powerhold.py"),
                         "--vectors", "5", "-o", str(hold)],
                        capture_output=True, text=True)
    if pr.returncode:
        raise SystemExit(f"powerhold failed:\n{pr.stderr}")
    hv = vectors_of(hold)
    gnd = [d for d, (t, lab) in slots.items() if lab == "GND"]
    vcc = [d for d, (t, lab) in slots.items() if lab == "VCC"]
    check("powerhold: 5 identical vectors", len(hv) == 5 and len(set(map(tuple, hv))) == 1)
    check("powerhold: G on every GND pin", all(hv[0][d - 1] == "G" for d in gnd),
          f"DIP {gnd}")
    check("powerhold: V on every VCC pin", all(hv[0][d - 1] == "V" for d in vcc),
          f"DIP {vcc}")
    check("powerhold: X everywhere else -- it must DRIVE nothing",
          all(tok == "X" for i, tok in enumerate(hv[0])
              if i + 1 not in gnd + vcc),
          f"{40 - len(gnd) - len(vcc)} pin(s)")

    # --- the board comes from the .pins ------------------------------------
    # A design written for another board is tested through that board's map.
    # The alternate map below is the breakout with two differences: DIP 8 and
    # DIP 9 swap TQFP pins, and GND moves from DIP 20 to DIP 19 (whose I/O moves
    # to 20). Read through the wrong map, every check here lands on the wrong pin.
    alt_dir = tmp / "altboard"
    alt_dir.mkdir()
    out_lines = []
    for line in (REPO / "boards" / "breakout-map.txt").read_text().splitlines():
        f = line.split("#", 1)[0].split()
        if len(f) >= 3 and f[0] in ("8", "9", "19", "20"):
            line = {"8": "8   3   IO3", "9": "9   2   IO2",
                    "19": "19  4,16,24,36  GND", "20": "20  18  IO18"}[f[0]]
        out_lines.append(line)
    (alt_dir / "alt-map.txt").write_text("\n".join(out_lines) + "\n")
    (alt_dir / "alt.pins").write_text("board alt\na  8  in\ny  7  out\n")
    (alt_dir / "alt.truth").write_text("0 0\n1 1\n")
    pr = run([str(alt_dir / "alt.pins"), str(alt_dir / "alt.truth"), "--top", "alt",
              "-o", str(tmp / "alt.xml")])
    av = vectors_of(tmp / "alt.xml")
    check("a .pins naming its board is tested through THAT map",
          "alt-map.txt" in pr.stdout, pr.stdout.splitlines()[1] if pr.stdout else "")
    check("the input written at DIP 8 is driven on DIP 8 (the old map puts it on 9)",
          [row[8 - 1] for row in av] == ["0", "1"] and [row[9 - 1] for row in av] == ["0", "0"],
          f"DIP8 {[r[7] for r in av]} DIP9 {[r[8] for r in av]}")
    check("that board's GND is G (DIP 19), its I/O is not (DIP 20)",
          av[0][19 - 1] == "G" and av[0][20 - 1] != "G",
          f"DIP19 {av[0][18]} DIP20 {av[0][19]}")
    pr = run([str(alt_dir / "alt.pins"), str(alt_dir / "alt.truth"), "--top", "alt",
              "--board-map", str(REPO / "boards" / "breakout-map.txt"),
              "-o", str(tmp / "no.xml")], expect_ok=False)
    check("a --board-map that disagrees with the .pins is refused by name",
          pr.returncode != 0 and p_named(pr),
          pr.stderr.splitlines()[0][:72] if pr.stderr else "ACCEPTED")
    hold2 = tmp / "hold_alt.xml"
    pr = subprocess.run([sys.executable, str(HERE / "powerhold.py"), "--vectors", "2",
                         "--pins", str(alt_dir / "alt.pins"), "-o", str(hold2)],
                        capture_output=True, text=True)
    hv2 = vectors_of(hold2) if pr.returncode == 0 else [[]]
    check("powerhold --pins takes G/V from that board (G on DIP 19, not 20)",
          pr.returncode == 0 and hv2[0][19 - 1] == "G" and hv2[0][20 - 1] == "X",
          (pr.stderr or pr.stdout).strip().splitlines()[0][:72])

    print()
    if fails:
        print(f"FAILED: {len(fails)} check(s): {', '.join(fails)}")
        return 1
    print("all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
