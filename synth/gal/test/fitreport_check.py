#!/usr/bin/env python3
"""The GAL fit report (`build/<top>-fit.txt`, fitreport.py) vs the fuse map.

The report is built from what the assembler meant; this checks it against what
the `.jed` holds, for every 16V8 / 20V8 / 22V10 design the silicon gate knows
plus olmcin16 (inputs on 16V8 OLMC pins 12 and 13,
and one input nothing reads):

  * one row per package pin, each naming the .pins signal and role (read from
    the .pins here, not through assemble.parse_pins), NC otherwise;
  * the pins with a PT count are exactly the outputs the fuses drive;
  * each output's PT count is the number of terms decoded from its rows, out of
    the datasheet budget for its cell (written out below, not dev.pt_budget);
  * "not read by any output" exactly on the input pins no array row reads (sum,
    output-enable, reset or preset);
  * one entry per output cell. An output's equation, read back from the text
    into terms over pins, is the set of terms decoded from its rows; the cell's
    inverter is on exactly where the sum is written !( ... ); `.D` exactly on a
    registered cell. Every other cell says "used as an input" exactly where the
    .pins puts an input on it, else "not used".

A missing report is a failure, not a skip. Run inside the yosys-dev container
(front.py needs Yosys):

    docker exec yosys-dev bash -lc 'cd /share/synth/gal && python3 test/fitreport_check.py'
"""

import re
import subprocess
import sys
from pathlib import Path

GAL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GAL))
sys.path.insert(0, str(GAL / "test"))
import devices                      # noqa: E402
from devices import _galv8          # noqa: E402
import assemble                     # noqa: E402  (read_jed_fuses only)
from silicon_gate import DESIGNS    # noqa: E402

OUT = GAL / "build" / "fitreport"

# Product terms per cell, from the datasheets. 22V10: by pin, 14..23.
BUDGET_22V10 = dict(zip(range(14, 24), [8, 10, 12, 14, 16, 16, 14, 12, 10, 8]))

ROW = re.compile(r"^\s+(\d+)\s+(\S+)\s+(\S+)(?:\s+OLMC (\d+))?"
                 r"(?:\s+(\d+) of (\d+))?(?:\s+(.*))?$")
CELL = re.compile(r"^  pin\s+(\d+)  OLMC (\d+)  (\S+)\s+(.*)$")
EQN = re.compile(r"^      (\S+?)(\.D)? = (.*)$")
CONT = re.compile(r"^\s+\| (.*)$")


def read_pins(path):
    pins = {}
    for raw in Path(path).read_text().splitlines():
        f = raw.split("#", 1)[0].split()
        if f:
            pins[int(f[1])] = (f[0], f[2])
    return pins


def read_report(path):
    rows, on = {}, False
    for ln in Path(path).read_text().splitlines():
        if ln.strip().startswith("pin  signal"):
            on = True
            continue
        if on:
            if not ln.strip():
                break
            m = ROW.match(ln)
            if not m:
                raise ValueError(f"unparsed row: {ln!r}")
            pin, sig, use, cell, used, of, notes = m.groups()
            rows[int(pin)] = {"signal": sig, "use": use,
                              "pts": (int(used), int(of)) if used else None,
                              "notes": notes or ""}
    return rows


def read_cells(path):
    """The Output cells section -> {pin: {olmc, signal, what, lhs, reg, rhs}}."""
    cells, cur, on = {}, None, False
    for ln in Path(path).read_text().splitlines():
        if ln.startswith("== "):
            on = ln.startswith("== Output cells")
            continue
        if not on:
            continue
        m = CELL.match(ln)
        if m:
            pin, olmc, sig, what = m.groups()
            if int(pin) in cells:
                raise ValueError(f"pin {pin} has two cell entries")
            cur = cells[int(pin)] = {"olmc": int(olmc), "signal": sig, "what": what,
                                     "lhs": None, "reg": False, "rhs": None}
            continue
        if cur is None:
            continue
        m = EQN.match(ln)
        if m and cur["rhs"] is None:
            cur["lhs"], cur["reg"], cur["rhs"] = m.group(1), bool(m.group(2)), m.group(3)
            continue
        m = CONT.match(ln)
        if m and cur["rhs"] is not None and not cur.get("done"):
            cur["rhs"] += " | " + m.group(1)
            continue
        if cur["rhs"] is not None:
            cur["done"] = True
    return cells


def parse_sum(rhs, name_pin):
    """`!( a & !b | c )` -> (inverted, {frozenset((pin, neg)), ...})."""
    rhs = rhs.strip()
    inverted = rhs.startswith("!(") and rhs.endswith(")")
    if inverted:
        rhs = rhs[2:-1]
    if rhs == "0":
        return inverted, set()
    terms = set()
    for t in rhs.split("|"):
        t = t.strip()
        if t == "1":
            terms.add(frozenset())
            continue
        lits = []
        for lit in t.split("&"):
            lit = lit.strip()
            neg = lit.startswith("!")
            name = lit.lstrip("!")
            if name not in name_pin:
                raise ValueError(f"equation names {name!r}, not in the .pins")
            lits.append((name_pin[name], neg))
        terms.add(frozenset(lits))
    return inverted, terms


def registered(dev, fuses, pin):
    i = dev.olmc_of_pin(pin)
    if dev.NAME == "GAL22V10":
        return fuses[dev.CONFIG_BASE + 2 * dev.config_index(i) + 1] == 0
    return (_galv8.mode_of(dev, fuses) == "registered"
            and fuses[dev.AC1_BASE + i] == 0)


def budget(dev, fuses, pin):
    if dev.NAME == "GAL22V10":
        return BUDGET_22V10[pin]
    syn, ac0 = fuses[dev.SYN_FUSE], fuses[dev.AC0_FUSE]
    ac1 = fuses[dev.AC1_BASE + dev.LAST_OLMC_PIN - pin]
    if syn == 1 and ac0 == 0:
        return 8                                  # simple: all 8 rows
    if syn == 1:
        return 7                                  # complex: row 0 is the OE
    return 8 if ac1 == 0 else 7                   # registered: flop 8, comb 7


def pins_read(dev, fuses):
    """Every pin any array row reads -- sum, output-enable, reset and preset rows
    alike: a row in use is not all 0, and it reads a pin where either of the
    pin's two columns is 0."""
    if dev.NAME == "GAL22V10":
        lits = dev._row_literals
    else:
        mode = _galv8.mode_of(dev, fuses)
        lits = lambda row: _galv8._row_literals(dev, row, mode)  # noqa: E731
    read = set()
    for r in range(dev.NUM_ROWS):
        row = fuses[r * dev.NUM_COLS:(r + 1) * dev.NUM_COLS]
        if any(row):
            t = lits(row)
            if isinstance(t, list):
                read |= {p for p, _ in t}
    return read


def check(top, pins_path, device):
    dev = devices.get(device)
    jed = OUT / f"{top}.jed"
    report = OUT / f"{top}-fit.txt"
    if not report.exists():
        return [f"no report {report.name}"]
    rows = read_report(report)
    pins = read_pins(pins_path)
    fuses = assemble.read_jed_fuses(jed)
    decoded = dev.decode(fuses)
    errs = []
    if sorted(rows) != list(range(1, dev.NUM_PINS + 1)):
        errs.append(f"rows for pins {sorted(rows)}, package has 1..{dev.NUM_PINS}")
    for pin, r in rows.items():
        want = pins.get(pin, ("GND" if pin == dev.GND_PIN else
                              "VCC" if pin == dev.VCC_PIN else "NC", None))
        if r["signal"] != want[0]:
            errs.append(f"pin {pin}: signal {r['signal']}, .pins says {want[0]}")
        if want[1] is not None and r["use"] != want[1]:
            errs.append(f"pin {pin}: use {r['use']}, .pins says {want[1]}")
    shown = {p for p, r in rows.items() if r["pts"]}
    if shown != set(decoded):
        errs.append(f"outputs in report {sorted(shown)}, in fuses {sorted(decoded)}")
    read = pins_read(dev, fuses)
    read |= {p for p, (_, role) in pins.items() if role == "clk"}
    for pin, r in rows.items():
        if pin in decoded:
            terms, active_high = decoded[pin]
            want = (len(terms), budget(dev, fuses, pin))
            if r["pts"] != want:
                errs.append(f"pin {pin}: PTs {r['pts']}, fuses {want}")
        elif pin in pins and pins[pin][1] in ("in", "clk", "io"):
            if ("not read by any output" in r["notes"]) != (pin not in read):
                errs.append(f"pin {pin}: notes {r['notes']!r}, fuses "
                            f"{'read' if pin in read else 'not read'}")
    cells = read_cells(report)
    olmc_pins = {p for p in range(1, dev.NUM_PINS + 1) if dev.olmc_of_pin(p) is not None}
    if set(cells) != olmc_pins:
        errs.append(f"cell entries for pins {sorted(cells)}, OLMC pins {sorted(olmc_pins)}")
    name_pin = {sig: p for p, (sig, _) in pins.items()}
    for pin, c in cells.items():
        if c["olmc"] != dev.olmc_of_pin(pin):
            errs.append(f"pin {pin}: cell says OLMC {c['olmc']}")
        if pin not in decoded:
            want = ("used as an input" if pins.get(pin, (0, ""))[1] in ("in", "clk")
                    else "not used")
            if c["what"] != want:
                errs.append(f"pin {pin}: cell says {c['what']!r}, want {want!r}")
            continue
        terms, active_high = decoded[pin]
        if c["what"] != f"{len(terms)} of {budget(dev, fuses, pin)} product terms":
            errs.append(f"pin {pin}: cell says {c['what']!r}, fuses {len(terms)} of "
                        f"{budget(dev, fuses, pin)}")
        if c["rhs"] is None:
            errs.append(f"pin {pin}: no equation")
            continue
        if c["lhs"] != pins[pin][0]:
            errs.append(f"pin {pin}: equation for {c['lhs']}, .pins says {pins[pin][0]}")
        if c["reg"] != registered(dev, fuses, pin):
            errs.append(f"pin {pin}: .D {'shown' if c['reg'] else 'missing'}")
        inverted, eq = parse_sum(c["rhs"], name_pin)
        if inverted != (not active_high):
            errs.append(f"pin {pin}: equation {'inverts' if inverted else 'does not invert'}, "
                        f"fuses {'active-high' if active_high else 'inverted'}")
        if eq != {frozenset(t) for t in terms}:
            errs.append(f"pin {pin}: equation {c['rhs']!r} is not the fuses' sum")
    return errs


def build(top, src, pins, device):
    for f in (f"{top}.jed", f"{top}-fit.txt"):       # never check a stale report
        (OUT / f).unlink(missing_ok=True)
    subprocess.run([sys.executable, "front.py", "--top", top, src, "-o", str(OUT)],
                   cwd=GAL, capture_output=True, check=True)
    subprocess.run([sys.executable, "assemble.py", str(OUT / f"{top}.json"), pins,
                    "--top", top, "--device", device, "-o", str(OUT / f"{top}.jed")],
                   cwd=GAL, capture_output=True, check=True)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    olmcin = OUT / "olmcin16.pins"
    # c on pin 4 is in the .pins and read by nothing: the "not read" case
    olmcin.write_text("a 2 in\nb 3 in\nc 4 in\np12 12 in\np13 13 in\n"
                      "y0 19 out\ny1 18 out\ny2 17 out\n")
    todo = [(d[0], d[1], d[2], d[3]) for d in DESIGNS]
    todo.append(("olmcin16", "test/olmcin16.v", str(olmcin), "GAL16V8"))
    bad = 0
    for top, src, pins, device in todo:
        try:
            build(top, src, pins, device)
            errs = check(top, GAL / pins, device)
        except (subprocess.CalledProcessError, ValueError) as e:
            errs = [f"{type(e).__name__}: {e}"]
        print(f"  {'ok  ' if not errs else 'FAIL'} {top} ({device})")
        for e in errs:
            print(f"         {e}")
        bad += bool(errs)
    print(f"fitreport_check: {len(todo) - bad}/{len(todo)} reports match their fuses")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
