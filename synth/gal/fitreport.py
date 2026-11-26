"""The fit report for a GAL16V8 / GAL20V8 / GAL22V10 build, written next to the
`.jed` by assemble.py:

    build/<top>-fit.txt

Like the ATF15xx flow's report (synth/atf-fit/fitreport.py): the pinout as a DIP
diagram and as a table, then one entry per output cell -- what it computes, in
signal names, how many of its product terms that takes, and how its pin is
driven -- and totals.

It is built from what the assembler wrote -- the resolved outputs and the pin
map -- not decoded from the `.jed`. test/fitreport_check.py then checks it
against an independent decode of the fuses.

Nothing here is timestamped, so the same build gives the same report.
"""

WIDTH = 76


def build(dev, device, top, pinmap, outputs, mode):
    """The report's content as plain data: one row per package pin, one entry
    per output cell, and totals."""
    by_pin = {p: (sig, role) for sig, (p, role) in pinmap.items()}
    names = {p: sig for sig, (p, _) in pinmap.items()}
    read = {p for o in outputs.values()
            for t in (o.terms + ([o.oe_term] if o.oe_term else []))
            for p, _ in t}
    read |= {p for o in outputs.values() if o.registered for p in [o.clock_pin]}
    for o in outputs.values():
        for ctl in (o.async_reset, o.sync_preset):
            read |= {p for p, _ in (ctl or [])}
    out_of_pin = {pinmap[s][0]: (s, o) for s, o in outputs.items()}
    rows, cells, pts, of_pts, n_out = [], [], 0, 0, 0
    for pin in range(1, dev.NUM_PINS + 1):
        sig, role = by_pin.get(pin, (None, None))
        i = dev.olmc_of_pin(pin)
        so = out_of_pin.get(pin)
        o = so[1] if so else None
        row = {"pin": pin, "signal": sig or ("GND" if pin == dev.GND_PIN else
                                             "VCC" if pin == dev.VCC_PIN else "NC"),
               "use": {None: "-"}.get(role, role) if pin not in
                      (dev.GND_PIN, dev.VCC_PIN) else "supply",
               "cell": "" if i is None else f"OLMC {i}",
               "pts": "", "notes": ""}
        if i is not None:
            budget = dev.pt_budget(i, mode, bool(o and o.registered))
            of_pts += budget
            cell = {"pin": pin, "olmc": i, "signal": sig, "budget": budget}
        if o is not None:
            n_out += 1
            pts += len(o.terms)
            row["pts"] = f"{len(o.terms)} of {budget}"
            cell.update(_cell(dev, sig, o, names))
        elif role in ("in", "clk", "io") and pin not in read:
            row["notes"] = "not read by any output"
        elif role in ("in", "clk") and i is not None:
            row["notes"] = "output cell used as an input"
        if i is not None:
            if o is None:
                cell["what"] = ("used as an input" if role in ("in", "clk")
                                else "not used")
            cells.append(cell)
        rows.append(row)
    ins = sum(1 for p, r in by_pin.values() if r in ("in", "clk", "io"))
    budgets = sorted({dev.pt_budget(i, mode, False) for i in range(dev.NUM_OLMCS)}
                     | {c["budget"] for c in cells})
    return {"device": device, "top": top, "pins": dev.NUM_PINS, "mode": mode,
            "v8": hasattr(dev, "AC0_FUSE"), "rows": rows, "cells": cells,
            "budgets": budgets,
            "totals": {"cells": n_out, "of_cells": dev.NUM_OLMCS,
                       "pts": pts, "of_pts": of_pts, "inputs": ins}}


def _lit(pin, neg, names):
    return ("!" if neg else "") + names.get(pin, f"pin{pin}")


def _term(term, names):
    return " & ".join(_lit(p, n, names) for p, n in term) if term else "1"


def _cell(dev, sig, o, names):
    """An output cell's equation and drive, in signal names."""
    if not o.terms:
        rhs = ["0"]
    else:
        rhs = [_term(t, names) for t in o.terms]
    lhs = sig + (".D" if o.registered else "")
    how = []
    if o.registered:
        how.append(f"registered: loads on the rising edge of "
                   f"{names.get(o.clock_pin, f'pin{o.clock_pin}')} (pin {o.clock_pin})")
    if o.oe_term is not None:
        how.append(f"driven only while {sig}.OE = {_term(o.oe_term, names)}")
    elif o.registered and hasattr(dev, "OE_PIN"):
        how.append(f"driven only while pin {dev.OE_PIN} (the chip's /OE) is low")
    else:
        how.append("always driven")
    if o.async_reset is not None:
        how.append(f"async {'set to 1' if o.async_set else 'reset to 0'} while "
                   f"{_term(o.async_reset, names)} (the AR term every register shares)")
    if o.sync_preset is not None:
        how.append(f"set to 1 on a clock while {_term(o.sync_preset, names)} "
                   f"(the SP term every register shares)")
    return {"what": "output", "used": len(o.terms), "lhs": lhs, "rhs": rhs,
            "inverted": o.inverted, "how": how}


def _equation(c):
    """`lhs = t1 | t2 ...`, the sum wrapped in !( ) when the cell inverts it,
    folded at the `|` to fit WIDTH."""
    head = f"{c['lhs']} = " + ("!(" if c["inverted"] else "")
    tail = ")" if c["inverted"] else ""
    lines, cur = [], head
    for k, t in enumerate(c["rhs"]):
        piece = t if k == 0 else " | " + t
        if k and len(cur) + len(piece) > WIDTH - 6:
            lines.append(cur)
            cur = " " * (len(head) - 2) + "| " + t
        else:
            cur += piece
    lines.append(cur + tail)
    return lines


def _pct(n, d):
    return f"{n}/{d} ({100 * n // d if d else 0}%)"


def _dip(report):
    """Pins 1..N/2 down the left, N/2+1..N up the right."""
    by = {r["pin"]: r["signal"] for r in report["rows"]}
    n = report["pins"]
    half = n // 2
    lw = max(len(by[i]) for i in range(1, half + 1))
    ind = " " * (lw + 2)
    title = {half // 2 - 1: report["device"], half // 2 + 1: f"DIP-{n}"}
    out = [ind + "+" + "-" * 7 + "u" + "-" * 7 + "+"]
    for i in range(half):
        left, right = i + 1, n - i
        out.append(f"{by[left]:>{lw}} -|{left:<3}{title.get(i, ''):^9}{right:>3}|- {by[right]}")
    out.append(ind + "+" + "-" * 15 + "+")
    return out


MODE = {"simple": "combinational, every output always driven",
        "complex": "combinational with tri-state outputs",
        "registered": "registered"}


def _cells_intro(report):
    b = report["budgets"]
    if not report["v8"]:
        has = f"{b[0]} to {b[-1]} by pin, plus an output-enable term not counted here"
    elif report["mode"] == "simple":
        has = "8 each"
    elif report["mode"] == "complex":
        has = "7 each in this mode: the 8th is the output enable"
    else:
        has = "8 for a registered output, 7 for the others (the 8th is the output enable)"
    return ["  Each output pin has an output cell (OLMC): product terms, each an AND",
            "  of inputs, ORed together, optionally inverted, then the pin's driver.",
            "  How many terms a cell has is fixed by the chip.",
            f"  {report['device']}: {has}.",
            f"  \"1 of {b[-1]}\" = this output uses 1 of the {b[-1]} terms its cell has.",
            "  & is AND, | is OR, ! is NOT; !( ... ) is the cell's inverter."]


def render(report):
    t = report["totals"]
    L = [f"fit report: {report['top']}",
         f"device {report['device']} / DIP-{report['pins']}",
         f"mode: {MODE[report['mode']]}",
         f"uses {_pct(t['cells'], t['of_cells'])} of the output cells, "
         f"{_pct(t['pts'], t['of_pts'])} of the product terms",
         "", "== Pinout " + "=" * 60, ""]
    L += ["  " + ln for ln in _dip(report)]
    L += ["", "  NC = not used by this design.", ""]
    w = max(len(r["signal"]) for r in report["rows"])
    L.append(f"  pin  {'signal':<{w}}  use     cell     product terms")
    for r in report["rows"]:
        L.append(f"  {r['pin']:>3}  {r['signal']:<{w}}  {r['use']:<6}  "
                 f"{r['cell']:<7}  {r['pts']:<13}  {r['notes']}".rstrip())
    L += ["", "== Output cells " + "=" * 54, ""]
    L += _cells_intro(report)
    for c in report["cells"]:
        L.append("")
        name = c["signal"] or "-"
        head = f"  pin {c['pin']:>2}  OLMC {c['olmc']}  {name}"
        if c["what"] != "output":
            L.append(f"{head:<44}{c['what']}")
            continue
        L.append(f"{head:<44}{c['used']} of {c['budget']} product terms")
        L += ["      " + ln for ln in _equation(c)]
        L += ["      " + h for h in c["how"]]
    L += ["", "== Totals " + "=" * 60, "",
          f"  output cells used        {_pct(t['cells'], t['of_cells'])}",
          f"  product terms            {_pct(t['pts'], t['of_pts'])}",
          f"  input pins               {t['inputs']}", ""]
    return "\n".join(L)
