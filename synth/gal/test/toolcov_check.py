#!/usr/bin/env python3
"""Tool-coverage regression for the synth/gal PLD flow.

Exercises the front.py/assemble.py code paths the functional designs
(decode*/busdec/hwtest) never reach, and asserts the tooling behaves correctly.
The suite runs once per supported device (GAL22V10 and GAL16V8), so each device
descriptor's encode/decode is covered:

  positive resolution branches   const-0, const-1, direct + inverted pass-through
                                 (test/toolcov.v), proven functionally by verify.py
  pass-through binds to input     fuse-level guard against the net_names self-loop
                                 bug (verify.py can't catch it — shared resolution)
  max OR-plane depth             fills the deepest OLMC exactly (16 PT on the
                                 22V10, 8 PT on the 16V8 simple mode)
  reject paths                   PT-budget overflow, output on a non-OLMC pin,
                                 a signal with no pin assignment
  JEDEC checksum round-trip      declared *C == recompute from the written file
  signature round-trip           --sig lands in the signature line and decodes back
  inputs on OLMC pins            16V8 simple mode (AC1=1, WinCUPL's columns) and
                                 22V10 (S1=1, so the array reads the pin, not the
                                 cell's flip-flop)
  registered/complex V8 OLMCs     an unused or input OLMC is AC1=1 (never driven;
                                 its feedback is the pin): at AC1=0 it is enabled
                                 by the /OE pin (both modes; measured on silicon)

Combinational only. Run inside the yosys-dev container (front.py needs Yosys):

    docker exec yosys-dev bash -lc \\
        'cd /share/synth/gal && python3 test/toolcov_check.py'

Exit status is nonzero if any check fails, so it works as a regression gate.
"""

import re
import subprocess
import sys
from pathlib import Path

GAL = Path(__file__).resolve().parent.parent          # synth/gal
BUILD = GAL / "build"
sys.path.insert(0, str(GAL))
import devices
import assemble

BUILD.mkdir(exist_ok=True)
_results = []

# Per-device coverage config. olmc_pins = the OLMC pins toolcov.v's outputs
# (zero, one, buf_a, inv_a, sop) map to; maxdepth fills the deepest OLMC exactly;
# overflow places a 16-PT parity on a budget-limited OLMC to trip the reject path.
DEVICES = [
    {
        "name": "GAL22V10",
        "pins": "test/toolcov.pins",
        "olmc_pins": [14, 15, 16, 17, 18],
        "a_pin": 2,
        "maxdepth": {"top": "parity5", "src": "test/parity5.v", "nin": 5, "pin": 18, "pt": 16},
        "overflow": {"top": "parity5", "src": "test/parity5.v", "nin": 5, "pin": 14},
        "nonolmc_pin": 2,
    },
    {
        "name": "GAL16V8",
        "pins": "test/toolcov_16v8.pins",
        "olmc_pins": [12, 13, 14, 15, 16],
        "a_pin": 2,
        "maxdepth": {"top": "parity4", "src": "test/parity4.v", "nin": 4, "pin": 12, "pt": 8},
        "overflow": {"top": "parity5", "src": "test/parity5.v", "nin": 5, "pin": 12},
        "nonolmc_pin": 2,
    },
    {
        "name": "GAL20V8",
        "pins": "test/toolcov_20v8.pins",
        "olmc_pins": [15, 16, 17, 18, 19],
        "a_pin": 2,
        "maxdepth": {"top": "parity4", "src": "test/parity4.v", "nin": 4, "pin": 15, "pt": 8},
        "overflow": {"top": "parity5", "src": "test/parity5.v", "nin": 5, "pin": 15},
        "nonolmc_pin": 2,
    },
]


def check(name, ok, detail=""):
    _results.append(ok)
    print(f"  {'PASS' if ok else 'FAIL'}: {name}")
    if detail and not ok:
        print("".join(f"      {ln}\n" for ln in detail.strip().splitlines()), end="")


def run(script, *args):
    """Run one of the flow's python tools; return (returncode, combined output)."""
    p = subprocess.run([sys.executable, str(GAL / script), *map(str, args)],
                       capture_output=True, text=True, cwd=str(GAL))
    return p.returncode, p.stdout + p.stderr


def write_pins(name, rows):
    path = BUILD / name
    path.write_text("".join(f"{s} {pin} {role}\n" for s, pin, role in rows))
    return path


def parse_report(out):
    """assemble.py stdout -> {signal: product_term_count}."""
    pt = {}
    for m in re.finditer(r"^\s*(\S+)\s+pin\s+\d+\s+OLMC\s+\d+\s+(\d+)/\d+\s+PT", out, re.M):
        pt[m.group(1)] = int(m.group(2))
    return pt


def jed_checksum(fuses):
    s = byte = 0
    for k, b in enumerate(fuses):
        if b:
            byte |= 1 << (k % 8)
        if k % 8 == 7:
            s = (s + byte) & 0xFFFF
            byte = 0
    return (s + byte) & 0xFFFF


def read_sig(dev, jed_path):
    txt = Path(jed_path).read_text(encoding="latin-1")
    m = re.search(rf"\*L0*{dev.SIG_BASE}\s+([01]{{{dev.SIG_BITS}}})", txt)  # padding-tolerant
    if not m:
        return None
    raw = bytes(int(m.group(1)[i * 8:i * 8 + 8], 2) for i in range(dev.SIG_BITS // 8))
    return raw.rstrip(b"\x00").decode("ascii", "replace")


def run_device(cfg):
    name = cfg["name"]
    dev = devices.get(name)
    pins = cfg["pins"]
    zero_p, one_p, buf_p, inv_p, sop_p = cfg["olmc_pins"]
    a_pin = cfg["a_pin"]
    jed = f"build/toolcov_{name}.jed"
    print(f"\n[{name}]")

    # -- positive: const + pass-through resolution branches --------------------
    rc, out = run("front.py", "--top", "toolcov", "test/toolcov.v", "-o", "build")
    check(f"[{name}] front.py synthesizes toolcov", rc == 0, out)
    rc, out = run("assemble.py", "build/toolcov.json", pins, "--top", "toolcov",
                  "--device", name, "-o", jed)
    check(f"[{name}] assemble toolcov (const + pass-through)", rc == 0, out)
    pt = parse_report(out)
    check(f"[{name}] const-0 output resolves to 0 product terms", pt.get("zero") == 0, out)
    check(f"[{name}] const-1 output resolves to 1 (empty) term",  pt.get("one") == 1, out)
    check(f"[{name}] pass-through output resolves to 1 term",      pt.get("buf_a") == 1, out)

    # buf_a = a must bind to the INPUT pin, not to buf_a's own OLMC pin. Regression
    # guard for the net_names self-loop bug; verify.py can't catch it (shared
    # resolution), so assert at the fuse level straight from the device model.
    dec = dev.decode(assemble.read_jed_fuses(BUILD / f"toolcov_{name}.jed"))
    check(f"[{name}] pass-through binds to the input pin, not itself",
          dec.get(buf_p) == ([[(a_pin, False)]], True),
          f"buf_a (pin{buf_p}) decoded to {dec.get(buf_p)}")

    rc, out = run("verify.py", jed, "--json", "build/toolcov.json",
                  "--pins", pins, "--top", "toolcov", "--device", name)
    check(f"[{name}] verify.py: const/pass-through jed matches RTL", rc == 0, out)

    # -- JEDEC checksum round-trip ---------------------------------------------
    txt = (BUILD / f"toolcov_{name}.jed").read_text(encoding="latin-1")
    qf = int(re.search(r"\*QF(\d+)", txt).group(1))
    fuses = [0] * qf
    for mo in re.finditer(r"\*L(\d+)\s+([01\s]+?)(?=\*)", txt):
        base = int(mo.group(1))
        for off, ch in enumerate(re.sub(r"\s", "", mo.group(2))):
            fuses[base + off] = int(ch)
    declared = int(re.search(r"\*C([0-9A-Fa-f]+)", txt).group(1), 16)
    check(f"[{name}] JEDEC *C checksum round-trips", declared == jed_checksum(fuses),
          f"declared={declared:04X} recompute={jed_checksum(fuses):04X}")

    # -- signature (--sig) round-trip ------------------------------------------
    rc, out = run("assemble.py", "build/toolcov.json", pins, "--top", "toolcov",
                  "--device", name, "--sig", "COVER-7", "-o", f"build/toolcov_{name}_sig.jed")
    got = read_sig(dev, BUILD / f"toolcov_{name}_sig.jed")
    check(f"[{name}] --sig label round-trips through the signature line",
          rc == 0 and got == "COVER-7", f"read back {got!r}")

    # -- max OR-plane depth (fills the deepest OLMC exactly) -------------------
    md = cfg["maxdepth"]
    rc, out = run("front.py", "--top", md["top"], md["src"], "-o", "build")
    check(f"[{name}] front.py synthesizes {md['top']} ({md['pt']} PT)", rc == 0, out)
    p_max = write_pins(f"_{name}_max.pins",
                       [(f"a[{i}]", 2 + i, "in") for i in range(md["nin"])] + [("y", md["pin"], "out")])
    rc, out = run("assemble.py", f"build/{md['top']}.json", p_max, "--top", md["top"],
                  "--device", name, "-o", f"build/{name}_max.jed")
    check(f"[{name}] max-depth output fits {md['pt']}/{md['pt']} PT",
          rc == 0 and parse_report(out).get("y") == md["pt"], out)

    # -- reject path: PT-budget overflow ---------------------------------------
    ov = cfg["overflow"]
    run("front.py", "--top", ov["top"], ov["src"], "-o", "build")
    p_over = write_pins(f"_{name}_over.pins",
                        [(f"a[{i}]", 2 + i, "in") for i in range(ov["nin"])] + [("y", ov["pin"], "out")])
    rc, out = run("assemble.py", f"build/{ov['top']}.json", p_over, "--top", ov["top"],
                  "--device", name, "-o", "build/_over.jed")
    check(f"[{name}] rejects PT-budget overflow",
          rc != 0 and bool(re.search(r"product terms", out)), out)

    # -- reject path: output on a non-OLMC pin ---------------------------------
    p_non = write_pins(f"_{name}_nonolmc.pins", [
        ("a", 2, "in"), ("b", 3, "in"), ("zero", zero_p, "out"), ("one", one_p, "out"),
        ("buf_a", buf_p, "out"), ("inv_a", inv_p, "out"), ("sop", cfg["nonolmc_pin"], "out")])
    rc, out = run("assemble.py", "build/toolcov.json", p_non, "--top", "toolcov",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] rejects output on a non-OLMC pin",
          rc != 0 and bool(re.search(r"not an OLMC pin", out)), out)

    # -- reject path: a referenced signal with no pin assignment ---------------
    # Omit input 'b' (used only by sop, not aliased to any output).
    p_miss = write_pins(f"_{name}_missing.pins", [
        ("a", 2, "in"), ("zero", zero_p, "out"), ("one", one_p, "out"),
        ("buf_a", buf_p, "out"), ("inv_a", inv_p, "out"), ("sop", sop_p, "out")])
    rc, out = run("assemble.py", "build/toolcov.json", p_miss, "--top", "toolcov",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] rejects a signal with no pin assignment",
          rc != 0 and bool(re.search(r"no pin assignment", out)), out)


def run_complex_16v8():
    """GAL16V8 complex-mode (tri-state) coverage — the OE/mode-selection paths the
    22V10 and simple mode never hit. The bit-exact + functional oracle diffs live
    in oracle/build_oracle.sh (cplxp/cplx1); these assert mode selection and the
    reject paths straight from the fuse map / exit codes."""
    name = "GAL16V8"
    dev = devices.get(name)
    print(f"\n[{name} complex]")

    # A tri-state output flips the whole chip to complex mode (AC0=1). The o7 row
    # uses the new 'io' role; the always-on o0 must still get AC1=1 (active I/O)
    # and an always-enabled OE row.
    rc, out = run("front.py", "--top", "cplxp", "test/cplxp.v", "-o", "build")
    p = write_pins("_cplxp.pins", [("a0", 2, "in"), ("a1", 3, "in"), ("a2", 4, "in"),
                                   ("a3", 5, "in"), ("o0", 12, "out"), ("o7", 19, "io")])
    rc, out = run("assemble.py", "build/cplxp.json", p, "--top", "cplxp",
                  "--device", name, "-o", "build/_cplxp.jed")
    f = assemble.read_jed_fuses(BUILD / "_cplxp.jed")
    check(f"[{name}] tri-state design selects complex mode (AC0=1)",
          rc == 0 and f[dev.AC0_FUSE] == 1, out)
    check(f"[{name}] always-on output in complex mode gets AC1=1",
          f[dev.AC1_BASE + dev.olmc_of_pin(12)] == 1, out)

    # An all-always-on design stays in simple mode (AC0=0).
    f2 = assemble.read_jed_fuses(BUILD / f"toolcov_{name}.jed")
    check(f"[{name}] all-always-on design stays simple mode (AC0=0)",
          f2[dev.AC0_FUSE] == 0)

    # reject: an OR (multi-PT) tri-state enable — the GAL OE is a single PT.
    run("front.py", "--top", "cplx_oren", "test/cplx_oren.v", "-o", "build")
    p = write_pins("_oren.pins", [("a0", 2, "in"), ("a1", 3, "in"), ("d", 4, "in"),
                                  ("y", 12, "out")])
    rc, out = run("assemble.py", "build/cplx_oren.json", p, "--top", "cplx_oren",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] rejects an OR (multi-PT) tri-state enable",
          rc != 0 and bool(re.search(r"single product term", out)), out)

    # reject: complex mode's 7-PT budget — an 8-PT always-on output no longer fits
    # once a sibling tri-state drags the chip into complex mode.
    run("front.py", "--top", "cplx_over", "test/cplx_over.v", "-o", "build")
    p = write_pins("_cover.pins", [("a0", 2, "in"), ("a1", 3, "in"), ("a2", 4, "in"),
                                   ("a3", 5, "in"), ("en", 6, "in"), ("y", 12, "out"),
                                   ("z", 13, "out")])
    rc, out = run("assemble.py", "build/cplx_over.json", p, "--top", "cplx_over",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] complex mode drops the budget to 7 PT (8-PT output rejected)",
          rc != 0 and "product terms" in out and "complex" in out, out)

    # bidirectional feedback: an I/O pin (fbex.p13, pin 13) read back into another
    # output binds to its feedback column, not a primary input. Straight from the
    # fuse map: y = p13 & a2 must contain a literal on pin 13.
    rc, out = run("front.py", "--top", "fbex", "test/fbex.v", "-o", "build")
    rc, out = run("assemble.py", "build/fbex.json", "test/fbex.pins", "--top", "fbex",
                  "--device", name, "-o", "build/_fbex.jed")
    dec = dev.decode(assemble.read_jed_fuses(BUILD / "_fbex.jed"))
    y_terms = dec.get(12, ([], None))[0]
    check(f"[{name}] I/O feedback literal binds to the source pin (13)",
          rc == 0 and any((13, False) in t for t in y_terms),
          f"y (pin12) decoded terms = {y_terms}")

    # reject: reading back an output-only OLMC pin (12/19 have no feedback path).
    run("front.py", "--top", "fbbad", "test/fbbad.v", "-o", "build")
    p = write_pins("_fbbad.pins", [("a0", 2, "in"), ("a1", 3, "in"), ("a2", 4, "in"),
                                   ("p12", 12, "io"), ("y", 13, "out")])
    rc, out = run("assemble.py", "build/fbbad.json", p, "--top", "fbbad",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] rejects reading back an output-only pin (no feedback)",
          rc != 0 and "no feedback" in out, out)


def run_simple_olmc_inputs_16v8():
    """GAL16V8 simple mode: OLMC pins used as INPUTS, and OLMCs left unused.

    The column an OLMC pin arrives on in simple mode is NOT its complex-mode one;
    gal16v8.SIMPLE_OLMC_COL holds the evidence. These checks
    pin the assembler to that evidence straight from the fuse map, prove the
    decode round-trips, and require that no OLMC the design does not name is
    left driving its pin (simple mode AC1=0 is an always-on output)."""
    name = "GAL16V8"
    dev = devices.get(name)
    print(f"\n[{name} simple-mode OLMC inputs]")

    rc, out = run("front.py", "--top", "olmcin16", "test/olmcin16.v", "-o", "build")
    p = write_pins("_olmcin16.pins", [("a", 2, "in"), ("b", 3, "in"), ("p12", 12, "in"),
                                      ("p13", 13, "in"), ("y0", 19, "out"),
                                      ("y1", 18, "out"), ("y2", 17, "out")])
    rc, out = run("assemble.py", "build/olmcin16.json", p, "--top", "olmcin16",
                  "--device", name, "-o", "build/_olmcin16.jed")
    ok = rc == 0
    check(f"[{name}] inputs on OLMC pins 12 and 13 assemble in simple mode", ok, out)
    if not ok:
        return
    f = assemble.read_jed_fuses(BUILD / "_olmcin16.jed")
    check(f"[{name}] ... and the chip is in simple mode (AC0=0)", f[dev.AC0_FUSE] == 0)
    ac1 = {pin: f[dev.AC1_BASE + dev.olmc_of_pin(pin)] for pin in range(12, 20)}
    check(f"[{name}] input pins 12, 13 and unused 14-16 are AC1=1 (not driven); "
          f"outputs 17-19 AC1=0", ac1 == {12: 1, 13: 1, 14: 1, 15: 1, 16: 1,
                                          17: 0, 18: 0, 19: 0}, f"AC1 = {ac1}")

    def cols_used(pin):
        i = dev.olmc_of_pin(pin)
        rows = [f[(i * 8 + r) * 32:(i * 8 + r + 1) * 32] for r in range(8)]
        return {c for row in rows if any(row) and not all(row)
                for c in range(32) if row[c] == 0}
    # y0 = p12 & a: p12 true on col 26 (the evidence), a on col 0 (pin 2).
    check(f"[{name}] pin 12 reads on column 26 (WinCUPL evidence)",
          26 in cols_used(19),
          f"y0 columns = {sorted(cols_used(19))}")
    # y1 = p13 & ~b: p13 true on col 22 -- NOT col 26, pin 13's complex-mode column.
    check(f"[{name}] pin 13 reads on column 22 (WinCUPL evidence)",
          22 in cols_used(18) and 26 not in cols_used(18),
          f"y1 columns = {sorted(cols_used(18))}")
    rc, out = run("verify.py", "build/_olmcin16.jed", "--json", "build/olmcin16.json",
                  "--pins", p, "--top", "olmcin16", "--device", name)
    check(f"[{name}] the fuse map decodes back to the RTL (verify.py)", rc == 0, out)

    # An OLMC pin with no evidence is refused as a simple-mode input, by name.
    p = write_pins("_olmcin16_bad.pins", [("a", 2, "in"), ("b", 3, "in"), ("p12", 12, "in"),
                                          ("p13", 14, "in"), ("y0", 19, "out"),
                                          ("y1", 18, "out"), ("y2", 17, "out")])
    rc, out = run("assemble.py", "build/olmcin16.json", p, "--top", "olmcin16",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] an input on pin 14 in simple mode is refused (no evidence)",
          rc != 0 and "not established" in out, out)

    # Unused OLMCs on the 20V8 too (same core): toolcov_GAL20V8 drives 15-19.
    d20 = devices.get("GAL20V8")
    f20 = assemble.read_jed_fuses(BUILD / "toolcov_GAL20V8.jed")
    ac1_20 = {pin: f20[d20.AC1_BASE + d20.olmc_of_pin(pin)] for pin in range(15, 23)}
    check("[GAL20V8] simple mode: unused OLMCs 20-22 are AC1=1 (not driven)",
          f20[d20.AC0_FUSE] == 0 and all(ac1_20[p] == 1 for p in (20, 21, 22))
          and all(ac1_20[p] == 0 for p in range(15, 20)), f"AC1 = {ac1_20}")


def run_olmc_inputs_22v10():
    """Inputs on 22V10 OLMC pins (here 14 and 21). S1 picks what a cell feeds
    back: the pin (1) or its flip-flop (0). At 0 the array reads a flip-flop and
    the pin is ignored, which verify.py alone does not see: its decode reads the
    literal as the pin."""
    name = "GAL22V10"
    dev = devices.get(name)
    print(f"\n[{name} OLMC inputs]")
    rc, out = run("front.py", "--top", "olmcin16", "test/olmcin16.v", "-o", "build")
    p = write_pins("_olmcin22.pins", [("a", 2, "in"), ("b", 3, "in"), ("p12", 14, "in"),
                                      ("p13", 21, "in"), ("y0", 15, "out"),
                                      ("y1", 16, "out"), ("y2", 17, "out")])
    rc, out = run("assemble.py", "build/olmcin16.json", p, "--top", "olmcin16",
                  "--device", name, "-o", "build/_olmcin22.jed")
    check(f"[{name}] inputs on OLMC pins 14 and 21 assemble", rc == 0, out)
    if rc != 0:
        return
    f = assemble.read_jed_fuses(BUILD / "_olmcin22.jed")
    s1 = {pin: f[dev.CONFIG_BASE + 2 * dev.config_index(pin - 14) + 1]
          for pin in range(14, 24)}
    check(f"[{name}] input pins 14 and 21 are S1=1 (the array reads the pin); "
          f"unused 18-20, 22, 23 stay S1=0", s1 == {14: 1, 15: 1, 16: 1, 17: 1,
                                                    18: 0, 19: 0, 20: 0, 21: 1,
                                                    22: 0, 23: 0}, f"S1 = {s1}")
    oe = {pin: any(f[dev.OLMC_START_ROW[pin - 14] * dev.NUM_COLS:
                     (dev.OLMC_START_ROW[pin - 14] + 1) * dev.NUM_COLS])
          for pin in (14, 21)}
    check(f"[{name}] ... and never driven (OE rows all 0)", oe == {14: False, 21: False},
          f"OE row in use: {oe}")
    rc, out = run("verify.py", "build/_olmcin22.jed", "--json", "build/olmcin16.json",
                  "--pins", p, "--top", "olmcin16", "--device", name)
    check(f"[{name}] the fuse map decodes back to the RTL (verify.py)", rc == 0, out)
    f[dev.CONFIG_BASE + 2 * dev.config_index(0) + 1] = 0      # pin 14 back to S1=0
    try:
        dev.decode(f)
        refused = False
    except ValueError as e:
        refused = "pin 14" in str(e)
    check(f"[{name}] the decode refuses pin 14 read through a registered cell",
          refused)


def run_registered_olmc_config_v8():
    """Registered 16V8/20V8: every OLMC that is not a registered output must be
    AC1=1. At AC1=0 it is a registered output, driven whenever /OE is low, and its
    feedback column carries its flip-flop instead of the pin."""
    rc, out = run("front.py", "--top", "regin16", "test/regin16.v", "-o", "build")
    for name, pins, inp, outp in (("GAL16V8", (12, 19), 17, 19),
                                  ("GAL20V8", (15, 22), 20, 22)):
        dev = devices.get(name)
        print(f"\n[{name} registered: unused and input OLMCs]")
        pf = write_pins(f"_regin_{name}.pins", [("clk", 1, "clk"), ("a", 2, "in"),
                                                ("p", inp, "in"), ("q", outp, "out")])
        jed = f"build/_regin_{name}.jed"
        rc, out = run("assemble.py", "build/regin16.json", pf, "--top", "regin16",
                      "--device", name, "-o", jed)
        check(f"[{name}] a registered design reading OLMC pin {inp} assembles", rc == 0, out)
        if rc != 0:
            continue
        f = assemble.read_jed_fuses(GAL / jed)
        ac1 = {pin: f[dev.AC1_BASE + dev.olmc_of_pin(pin)]
               for pin in range(pins[0], pins[1] + 1)}
        want = {pin: (0 if pin == outp else 1) for pin in ac1}
        check(f"[{name}] only the flip-flop's OLMC (pin {outp}) is AC1=0; the input "
              f"(pin {inp}) and the unused ones are AC1=1", ac1 == want, f"AC1 = {ac1}")
        oe_rows = {pin: any(f[(dev.olmc_of_pin(pin) * 8) * dev.NUM_COLS:
                              (dev.olmc_of_pin(pin) * 8 + 1) * dev.NUM_COLS])
                   for pin in ac1 if pin != outp}
        check(f"[{name}] ... and their OE rows are all 0 (never driven)",
              not any(oe_rows.values()), f"OE row in use: {oe_rows}")
        rc, out = run("verify.py", jed, "--json", "build/regin16.json", "--pins", pf,
                      "--top", "regin16", "--device", name)
        check(f"[{name}] the fuse map decodes back to the RTL (verify.py)", rc == 0, out)
        f[dev.AC1_BASE + dev.olmc_of_pin(inp)] = 0            # the input back to AC1=0
        try:
            dev.decode(f)
            refused = False
        except ValueError as e:
            refused = f"pin {inp}" in str(e)
        check(f"[{name}] the decode refuses pin {inp} read through a registered cell",
              refused)


def run_complex_olmc_config_v8():
    """Complex 16V8/20V8: every OLMC that is not an output must be AC1=1. At
    AC1=0 its output enable is the /OE pin (11 / 13), so it drives whenever that
    pin is low (measured on a GAL20V8B)."""
    rc, out = run("front.py", "--top", "cplxin", "test/cplxin.v", "-o", "build")
    for name, pins, inp, outp in (("GAL16V8", (12, 19), 17, 19),
                                  ("GAL20V8", (15, 22), 20, 22)):
        dev = devices.get(name)
        print(f"\n[{name} complex: unused and input OLMCs]")
        pf = write_pins(f"_cplxin_{name}.pins", [("a", 2, "in"), ("en", 3, "in"),
                                                 ("p", inp, "in"), ("y", outp, "out")])
        jed = f"build/_cplxin_{name}.jed"
        rc, out = run("assemble.py", "build/cplxin.json", pf, "--top", "cplxin",
                      "--device", name, "-o", jed)
        check(f"[{name}] a tri-state design reading OLMC pin {inp} assembles", rc == 0, out)
        if rc != 0:
            continue
        f = assemble.read_jed_fuses(GAL / jed)
        check(f"[{name}] ... in complex mode (SYN=1, AC0=1)",
              f[dev.SYN_FUSE] == 1 and f[dev.AC0_FUSE] == 1)
        ac1 = {pin: f[dev.AC1_BASE + dev.olmc_of_pin(pin)]
               for pin in range(pins[0], pins[1] + 1)}
        check(f"[{name}] every OLMC is AC1=1 -- the output, the input (pin {inp}) "
              f"and the unused ones", set(ac1.values()) == {1}, f"AC1 = {ac1}")
        oe_rows = {pin: any(f[(dev.olmc_of_pin(pin) * 8) * dev.NUM_COLS:
                              (dev.olmc_of_pin(pin) * 8 + 1) * dev.NUM_COLS])
                   for pin in ac1 if pin != outp}
        check(f"[{name}] ... and the non-output OLMCs' OE rows are all 0 (never driven)",
              not any(oe_rows.values()), f"OE row in use: {oe_rows}")
        rc, out = run("verify.py", jed, "--json", "build/cplxin.json", "--pins", pf,
                      "--top", "cplxin", "--device", name)
        check(f"[{name}] the fuse map decodes back to the RTL (verify.py)", rc == 0, out)
        f[dev.AC1_BASE + dev.olmc_of_pin(inp)] = 0            # the input back to AC1=0
        try:
            dev.decode(f)
            refused = False
        except ValueError as e:
            refused = f"pin {inp}" in str(e) and f"pin {dev.OE_PIN}" in str(e)
        check(f"[{name}] the decode refuses pin {inp} read while its AC1=0 cell can "
              f"drive it", refused)


def run_registered_16v8():
    """GAL16V8 registered-mode coverage: mode selection + the front.py reject
    paths (async reset, multi-clock) that the bit-exact oracle probes don't hit."""
    name = "GAL16V8"
    dev = devices.get(name)
    print(f"\n[{name} registered]")

    # A D-flip-flop design selects registered mode: SYN=0, AC0=1; the flop's
    # macrocell gets AC1=0.
    rc, out = run("front.py", "--top", "regp", "test/regp.v", "-o", "build")
    check(f"[{name}] front.py accepts a single-clock D-FF", rc == 0, out)
    rc, out = run("assemble.py", "build/regp.json", "test/regp.pins", "--top", "regp",
                  "--device", name, "-o", "build/_regp.jed")
    f = assemble.read_jed_fuses(BUILD / "_regp.jed")
    check(f"[{name}] registered design sets SYN=0, AC0=1",
          rc == 0 and f[dev.SYN_FUSE] == 0 and f[dev.AC0_FUSE] == 1, out)
    check(f"[{name}] a registered macrocell gets AC1=0",
          f[dev.AC1_BASE + dev.olmc_of_pin(19)] == 0, out)

    # async reset: front.py now accepts the shape (device-neutral), but the V8 has
    # no global AR term, so assemble.py is the one that rejects it here.
    rc, out = run("front.py", "--top", "reg_async", "test/reg_async.v", "-o", "build")
    check(f"[{name}] front.py accepts async-reset-to-0 (device decides)", rc == 0, out)
    p = write_pins("_rasync.pins", [("clk", 1, "clk"), ("rst", 2, "in"),
                                    ("d", 3, "in"), ("q", 19, "out")])
    rc, out = run("assemble.py", "build/reg_async.json", p, "--top", "reg_async",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] assemble rejects async reset (no global AR on the V8)",
          rc != 0 and "async reset" in out and "no global AR" in out, out)

    # async reset's mirror: a sync preset has no global SP term on the V8 either.
    rc, out = run("front.py", "--top", "sp", "test/sp.v", "-o", "build")
    p = write_pins("_sp16.pins", [("clk", 1, "clk"), ("pre", 2, "in"),
                                  ("a0", 3, "in"), ("q0", 19, "out"), ("q1", 18, "out")])
    rc, out = run("assemble.py", "build/sp.json", p, "--top", "sp",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] assemble rejects sync preset (no global SP on the V8)",
          rc != 0 and "sync preset" in out and "no global SP" in out, out)

    # reject: a registered output with a per-pin tri-state OE — the V8 registered
    # macrocell uses the one global /OE pin, not a per-pin OE.
    rc, out = run("front.py", "--top", "regio", "test/regio.v", "-o", "build")
    p = write_pins("_regio16.pins", [("clk", 1, "clk"), ("oe", 2, "in"),
                                     ("a0", 3, "in"), ("q", 19, "out")])
    rc, out = run("assemble.py", "build/regio.json", p, "--top", "regio",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] rejects a registered output with a per-pin OE (global /OE only)",
          rc != 0 and "per-pin" in out and "global /OE" in out, out)

    # reject: more than one clock domain. The front end passes it on and the
    # DEVICE refuses it.
    rc, out = run("front.py", "--top", "reg_2clk", "test/reg_2clk.v", "-o", "build")
    if rc == 0:
        p2 = write_pins("_reg_2clk.pins", [("clk0", 1, "clk"), ("clk1", 2, "in"),
                                           ("d", 3, "in"), ("q0", 14, "out"),
                                           ("q1", 15, "out")])
        rc, out2 = run("assemble.py", "build/reg_2clk.json", p2, "--top", "reg_2clk",
                       "--device", name, "-o", "build/_reg_2clk.jed")
        out += out2
    check(f"[{name}] rejects multiple clock domains",
          rc != 0 and ("clock domain" in out or "one global clock" in out), out)


def run_registered_22v10():
    """GAL22V10 registered-mode coverage: the per-OLMC S1(ac1)/S0(xor) encoding
    (no global mode like the V8) and the /Q register-feedback column flip."""
    name = "GAL22V10"
    dev = devices.get(name)
    print(f"\n[{name} registered]")

    rc, out = run("front.py", "--top", "reg22", "test/reg22.v", "-o", "build")
    check(f"[{name}] front.py accepts a single-clock D-FF", rc == 0, out)
    rc, out = run("assemble.py", "build/reg22.json", "test/reg22.pins", "--top", "reg22",
                  "--device", name, "-o", "build/_reg22.jed")
    f = assemble.read_jed_fuses(BUILD / "_reg22.jed")
    # q0 = pin14 = OLMC 0; its config pair is at the REVERSED index.
    ci0 = dev.config_index(dev.olmc_of_pin(14))
    check(f"[{name}] a registered macrocell gets ac1(S1)=0",
          rc == 0 and f[dev.CONFIG_BASE + 2 * ci0 + 1] == 0, out)
    check(f"[{name}] a registered output stays active-high (xor=1)",
          f[dev.CONFIG_BASE + 2 * ci0] == 1, out)

    # /Q feedback flip: q1 (pin15) has D = q0. GALasm connects a registered
    # source on the COMPLEMENT column, so the raw fuse literal is (14, negated);
    # decode un-flips it back to the logical (14, False).
    row = dev.OLMC_START_ROW[dev.olmc_of_pin(15)] + 1   # q1's first OR (D) row
    base = row * dev.NUM_COLS
    q0_true, q0_comp = dev.PIN_TO_COL[14 - 1], dev.PIN_TO_COL[14 - 1] + 1
    check(f"[{name}] registered feedback binds the /Q (complement) column",
          f[base + q0_comp] == 0 and f[base + q0_true] == 1, out)
    dec = dev.decode(f)
    check(f"[{name}] decode un-flips the /Q feedback to logical Q0",
          dec.get(15, ([], None))[0] == [[(14, False)]],
          f"pin15 decoded terms = {dec.get(15)}")

    # async reset -> the global AR product term (row 0). front.py accepts the
    # `posedge clk or posedge rst` shape; the 22V10 folds it onto row 0.
    rc, out = run("front.py", "--top", "arst", "test/arst.v", "-o", "build")
    check(f"[{name}] front.py accepts an async-reset D-FF", rc == 0, out)
    rc, out = run("assemble.py", "build/arst.json", "test/arst.pins", "--top", "arst",
                  "--device", name, "-o", "build/_arst.jed")
    f = assemble.read_jed_fuses(BUILD / "_arst.jed")
    # AR is an ordinary product-term row at AR_ROW: rst (pin 3) clears its true
    # column, everything else in the row stays 1.
    ar_base = dev.AR_ROW * dev.NUM_COLS
    rst_true = dev.PIN_TO_COL[3 - 1]
    cleared = [c for c in range(dev.NUM_COLS) if f[ar_base + c] == 0]
    check(f"[{name}] async reset maps to the AR term (row 0 = RST on pin 3)",
          rc == 0 and cleared == [rst_true], f"AR row cleared columns = {cleared}")

    # sync preset -> the global SP product term (row 131). front.py accepts the
    # $_SDFF_PP1_ shape (preserved in synth_sop.ys); the 22V10 folds it onto row 131.
    rc, out = run("front.py", "--top", "sp", "test/sp.v", "-o", "build")
    check(f"[{name}] front.py accepts a sync-preset D-FF", rc == 0, out)
    rc, out = run("assemble.py", "build/sp.json", "test/sp.pins", "--top", "sp",
                  "--device", name, "-o", "build/_sp.jed")
    f = assemble.read_jed_fuses(BUILD / "_sp.jed")
    sp_base = dev.SP_ROW * dev.NUM_COLS
    pre_true = dev.PIN_TO_COL[2 - 1]             # pre on pin 2
    cleared = [c for c in range(dev.NUM_COLS) if f[sp_base + c] == 0]
    check(f"[{name}] sync preset maps to the SP term (row 131 = PRE on pin 2)",
          rc == 0 and cleared == [pre_true], f"SP row cleared columns = {cleared}")
    # AR and SP rows are mutually exclusive here: sp has no AR, arst has no SP.
    check(f"[{name}] the SP design leaves the AR row (row 0) empty",
          not any(f[dev.AR_ROW * dev.NUM_COLS + c] for c in range(dev.NUM_COLS)), out)

    # registered output + per-pin tri-state OE (Q.R + Q.E): the flop keeps its OE
    # row (row = OLMC start), so the OE term lands there while ac1 stays 0 (reg).
    rc, out = run("front.py", "--top", "regio", "test/regio.v", "-o", "build")
    check(f"[{name}] front.py accepts a registered tri-state output", rc == 0, out)
    rc, out = run("assemble.py", "build/regio.json", "test/regio.pins", "--top", "regio",
                  "--device", name, "-o", "build/_regio.jed")
    f = assemble.read_jed_fuses(BUILD / "_regio.jed")
    oe_base = dev.OLMC_START_ROW[dev.olmc_of_pin(14)] * dev.NUM_COLS   # q's OE row
    oe_true = dev.PIN_TO_COL[2 - 1]              # oe on pin 2
    oe_cleared = [c for c in range(dev.NUM_COLS) if f[oe_base + c] == 0]
    ci = dev.config_index(dev.olmc_of_pin(14))
    check(f"[{name}] registered output keeps its OE term (row = OE on pin 2) with ac1=0",
          rc == 0 and oe_cleared == [oe_true] and f[dev.CONFIG_BASE + 2 * ci + 1] == 0,
          f"OE row cleared = {oe_cleared}, ac1 = {f[dev.CONFIG_BASE + 2 * ci + 1]}")


def run_olmc_budgets_22v10():
    """GAL22V10 OLMC_SIZE, every entry. The 22V10's OR-plane depth VARIES per
    macrocell (8,10,12,14,16,16,14,12,10,8) and the table is the only statement of
    it. A wrong entry moves no fuse -- it only shifts the reject threshold -- so
    the probe22 bit-diff cannot see it, and before this check the upper half was
    asserted by nothing at all.

    Place a 16-PT parity on each OLMC in turn: it must be accepted exactly on the
    two 16-PT macrocells (OLMC 4 and 5) and rejected on the other eight."""
    name = "GAL22V10"
    dev = devices.get(name)
    print(f"\n[{name} OLMC budgets]")
    rc, out = run("front.py", "--top", "parity5", "test/parity5.v", "-o", "build")
    check(f"[{name}] front.py synthesizes parity5 (16 PT)", rc == 0, out)

    accepted, expected = [], []
    for i in range(dev.NUM_OLMCS):
        pin = dev.FIRST_OLMC_PIN + i
        budget = dev.pt_budget(i)
        if budget >= 16:
            expected.append(pin)
        p = write_pins(f"_budget_{pin}.pins",
                       [(f"a[{k}]", 2 + k, "in") for k in range(5)] + [("y", pin, "out")])
        rc, _ = run("assemble.py", "build/parity5.json", p, "--top", "parity5",
                    "--device", name, "-o", f"build/_budget_{pin}.jed")
        if rc == 0:
            accepted.append(pin)
    check(f"[{name}] a 16-PT cover fits exactly the two 16-PT OLMCs (pins 18,19)",
          accepted == expected,
          f"accepted on pins {accepted}, expected {expected}")
    check(f"[{name}] OLMC_SIZE budgets are the symmetric 8,10,12,14,16,16,14,12,10,8",
          [dev.pt_budget(i) for i in range(dev.NUM_OLMCS)]
          == [8, 10, 12, 14, 16, 16, 14, 12, 10, 8],
          f"got {[dev.pt_budget(i) for i in range(dev.NUM_OLMCS)]}")


def run_async_set_22v10():
    """GAL22V10 async SET-to-1. There is no async preset on a GAL: the global AR
    term only ever CLEARS the flop. It still maps, because the OLMC's S0 (xor)
    fuse sits DOWNSTREAM of the register, so a
    macrocell storing !Q behind an active-low output reads 1 at the pin when AR
    fires. Covers the encoding, the !D complement, and the feedback rule it turns
    on (an active-low registered pin feeds back the LOGICAL value, un-flipped)."""
    name = "GAL22V10"
    dev = devices.get(name)
    print(f"\n[{name} async set]")

    rc, out = run("front.py", "--top", "aset", "test/aset.v", "-o", "build")
    check(f"[{name}] front.py accepts an async-set D-FF ($_DFF_PP1_)", rc == 0, out)
    rc, out = run("assemble.py", "build/aset.json", "test/aset.pins", "--top", "aset",
                  "--device", name, "-o", "build/_aset.jed")
    f = assemble.read_jed_fuses(BUILD / "_aset.jed")

    # q0 (pin 14) is the async-SET output: registered (ac1=0) AND active-low
    # (xor=0). q1 (pin 15) is an ordinary async-RESET output and stays active-high
    # -- the two share the one AR row but land on opposite polarities.
    ci0 = dev.config_index(dev.olmc_of_pin(14))
    ci1 = dev.config_index(dev.olmc_of_pin(15))
    check(f"[{name}] the async-set macrocell is registered and ACTIVE-LOW",
          rc == 0 and f[dev.CONFIG_BASE + 2 * ci0 + 1] == 0
          and f[dev.CONFIG_BASE + 2 * ci0] == 0, out)
    check(f"[{name}] an async-reset output on the same chip stays active-high",
          f[dev.CONFIG_BASE + 2 * ci1] == 1, out)

    # Both flops ride the single global AR term (row 0 = rst on pin 3).
    ar_base = dev.AR_ROW * dev.NUM_COLS
    cleared = [c for c in range(dev.NUM_COLS) if f[ar_base + c] == 0]
    check(f"[{name}] async set rides the same global AR term (row 0 = RST on pin 3)",
          cleared == [dev.PIN_TO_COL[3 - 1]], f"AR row cleared columns = {cleared}")

    # The flop must hold !D, so q0's D row covers !a0 -- the COMPLEMENT column of
    # pin 2, not the true one. (D = a0 in the RTL.)
    d_base = (dev.OLMC_START_ROW[dev.olmc_of_pin(14)] + 1) * dev.NUM_COLS
    a0_true = dev.PIN_TO_COL[2 - 1]
    check(f"[{name}] the async-set flop stores !D (D row covers !a0)",
          f[d_base + a0_true] == 1 and f[d_base + a0_true + 1] == 0,
          f"q0 D row a0 columns = {f[d_base + a0_true]}, {f[d_base + a0_true + 1]}")

    # THE FEEDBACK RULE. q1's D = q0. The array taps /flop, BEFORE the xor, so an
    # active-low registered pin -- whose flop already holds the complement -- feeds
    # the logical value back on its TRUE column. Flipping it here would silently
    # invert q1. Fuse-level on purpose: verify.py shares the
    # resolution and cannot see it (cf. the net_names self-loop bug).
    fb_base = (dev.OLMC_START_ROW[dev.olmc_of_pin(15)] + 1) * dev.NUM_COLS
    q0_true = dev.PIN_TO_COL[14 - 1]
    check(f"[{name}] active-low registered feedback binds the TRUE column",
          f[fb_base + q0_true] == 0 and f[fb_base + q0_true + 1] == 1,
          f"q1 D row q0 columns = {f[fb_base + q0_true]}, {f[fb_base + q0_true + 1]}")
    dec = dev.decode(f)
    check(f"[{name}] decode reads the active-low feedback back as logical Q0",
          dec.get(15, ([], None))[0] == [[(14, False)]],
          f"pin15 decoded terms = {dec.get(15)}")

    # A V8 has no global AR term at all, so an async set is a clean reject there.
    rc, out = run("assemble.py", "build/aset.json", "test/aset.pins", "--top", "aset",
                  "--device", "GAL16V8", "-o", "build/_aset_v8.jed")
    check("[GAL16V8] assemble rejects async set (no global AR on the V8)",
          rc != 0 and "AR" in out, out)

    # !D is computed by multiplying out De Morgan, so exercise it past one literal:
    # !(ab + cd) = (!a+!b)(!c+!d) = !a!c + !a!d + !b!c + !b!d, and absorption must
    # drop the redundant products of !(a + ab) = !a.
    comp = assemble._complement_terms("t", [[(2, False), (3, False)],
                                            [(4, False), (5, False)]])
    check(f"[{name}] !D expansion multiplies out De Morgan (2x2 -> 4 terms)",
          sorted(comp) == sorted([[(2, True), (4, True)], [(2, True), (5, True)],
                                  [(3, True), (4, True)], [(3, True), (5, True)]]),
          f"got {comp}")
    check(f"[{name}] !D expansion absorbs redundant products",
          assemble._complement_terms("t", [[(2, False)],
                                           [(2, False), (3, False)]]) == [[(2, True)]],
          f"got {assemble._complement_terms('t', [[(2, False)], [(2, False), (3, False)]])}")
    check(f"[{name}] !D of a constant round-trips (0 <-> 1)",
          assemble._complement_terms("t", []) == [[]]
          and assemble._complement_terms("t", [[]]) == [])


def run_active_low_async():
    """An active-low async reset or set is the AR term's complement literal: rstn
    (pin 3) clears the COMPLEMENT column of AR_ROW and nothing else. Still refused:
    any async control on a V8, and a falling-edge clock on every part."""
    name = "GAL22V10"
    dev = devices.get(name)
    print(f"\n[{name} active-low async control]")
    ar_base = dev.AR_ROW * dev.NUM_COLS
    rstn_comp = dev.PIN_TO_COL[3 - 1] + 1
    for top, what in (("arstn", "reset"), ("asetn", "set")):
        rc, out = run("front.py", "--top", top, f"test/{top}.v", "-o", "build")
        rc, out = run("assemble.py", f"build/{top}.json", f"test/{top}.pins",
                      "--top", top, "--device", name, "-o", f"build/_{top}.jed")
        if rc != 0:
            check(f"[{name}] {top} assembles", False, out)
            continue
        f = assemble.read_jed_fuses(BUILD / f"_{top}.jed")
        cleared = [c for c in range(dev.NUM_COLS) if f[ar_base + c] == 0]
        check(f"[{name}] active-low async {what} maps to AR = /RSTN (pin 3)",
              cleared == [rstn_comp], f"AR row cleared columns = {cleared}")

    rc, out = run("front.py", "--top", "arstn", "test/arstn.v", "-o", "build")
    p = write_pins("_arstn16.pins", [("clk", 1, "clk"), ("a0", 2, "in"),
                                     ("rstn", 3, "in"), ("q0", 19, "out"),
                                     ("q1", 18, "out")])
    rc, out = run("assemble.py", "build/arstn.json", p, "--top", "arstn",
                  "--device", "GAL16V8", "-o", "build/_x.jed")
    check("[GAL16V8] rejects an active-low async reset (no global AR on the V8)",
          rc != 0 and "async reset" in out and "no global AR" in out, out)

    (BUILD / "_negclk.v").write_text(
        "module negclk (input wire clk, d, output reg q);\n"
        "    always @(negedge clk) q <= d;\nendmodule\n")
    rc, out = run("front.py", "--top", "negclk", "build/_negclk.v", "-o", "build")
    p = write_pins("_negclk.pins", [("clk", 1, "clk"), ("d", 2, "in"),
                                    ("q", 14, "out")])
    rc, out = run("assemble.py", "build/negclk.json", p, "--top", "negclk",
                  "--device", name, "-o", "build/_x.jed")
    check(f"[{name}] a falling-edge clock is refused by name",
          rc != 0 and "'q'" in out and "falling-edge" in out, out)


def run_registered_pin_read():
    """A flip-flop behind a bus pin that the design also reads. A registered cell
    feeds back its flip-flop, not its pin, so the bus pin must be a combinational
    copy of the flip-flop's own pin, and Q's D must read the bus pin. With no pin
    of its own for the flip-flop, the design is refused by name."""
    print("\n[registered pin read back]")
    for top, name, q, b in (("regpad", "GAL22V10", 14, 23),
                            ("regpad16", "GAL16V8", 19, 18),
                            ("regpad20", "GAL20V8", 22, 21)):
        dev = devices.get(name)
        rc, out = run("front.py", "--top", top, f"test/{top}.v", "-o", "build")
        rc, out = run("assemble.py", f"build/{top}.json", f"test/{top}.pins",
                      "--top", top, "--device", name, "-o", f"build/_{top}.jed")
        if rc != 0:
            check(f"[{name}] {top} assembles", False, out)
            continue
        dec = dev.decode(assemble.read_jed_fuses(BUILD / f"_{top}.jed"))
        check(f"[{name}] the bus pin {b} is a copy of Q's pin {q}",
              dec.get(b, ([], None))[0] == [[(q, False)]],
              f"pin {b} decoded terms = {dec.get(b)}")
        check(f"[{name}] Q's D reads the bus pin {b}",
              any((b, False) in t for t in dec.get(q, ([], None))[0]),
              f"pin {q} decoded terms = {dec.get(q)}")
        if name == "GAL22V10":
            ci = dev.config_index(dev.olmc_of_pin(b))
            f = assemble.read_jed_fuses(BUILD / f"_{top}.jed")
            check(f"[{name}] the bus pin's cell is combinational (ac1=1)",
                  f[dev.CONFIG_BASE + 2 * ci + 1] == 1, out)

    rc, out = run("front.py", "--top", "regpadx", "test/regpadx.v", "-o", "build")
    rc, out = run("assemble.py", "build/regpadx.json", "test/regpadx.pins",
                  "--top", "regpadx", "--device", "GAL22V10", "-o", "build/_x.jed")
    check("[GAL22V10] a read bus pin whose flip-flop has no pin is refused by name",
          rc != 0 and "'B' is read back from its pin" in out
          and "no pin of its own" in out, out)


def main():
    print("toolcov_check: tool-coverage regression for synth/gal")
    for cfg in DEVICES:
        run_device(cfg)
    run_complex_16v8()
    run_simple_olmc_inputs_16v8()
    run_olmc_inputs_22v10()
    run_registered_16v8()
    run_registered_olmc_config_v8()
    run_complex_olmc_config_v8()
    run_registered_22v10()
    run_olmc_budgets_22v10()
    run_async_set_22v10()
    run_registered_pin_read()
    run_active_low_async()
    n = len(_results)
    passed = sum(_results)
    print(f"\ntoolcov_check: {passed}/{n} checks passed "
          f"({len(DEVICES)} devices)")
    sys.exit(0 if passed == n else 1)


if __name__ == "__main__":
    main()
