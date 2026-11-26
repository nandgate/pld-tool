"""The fit report: what `fit.py` built, written next to the `.jed`.

    build/<top>-fit.txt

Four sections:

  * the pinout, as a diagram and as a table. With a `board` line in the
    `.pins` it is the BOARD that is drawn -- a DIP-40 for the breakout, in DIP
    numbers, since that is what gets wired and counted -- with the TQFP pin
    beside each row; without one, the TQFP44 package;
  * the placement: every macrocell the fit uses and what it holds;
  * per-block usage: macrocells, I/O pads, foldbacks, product terms, UIM fan-in
    (usually the binding constraint) and cascades;
  * totals.

No equations.

It is built from the PLACEMENT -- what the fitter intended -- not decoded from
the `.jed`. `test/test_fitreport.py` then checks its numbers against an
independent decode of the fuses; a report decoded from our own fuses with our
own decoder would agree with itself whatever either did.

Nothing here is timestamped, so the same fit gives the same report.
"""

from collections import defaultdict

from model import DEVICE_OPTION_DEFAULT

PT_PER_MC = 5
FANIN_PER_BLOCK = 40


class ReportError(Exception):
    """The placement names something this report cannot account for."""


# ---- the numbers ------------------------------------------------------------

def _literal_terms(cell):
    """Every product term a cell's own row spends, as literal lists: the sum
    rows, then PT4 (product-term clock or clock enable) and PT5 (OE or async
    set) when they carry logic. A term with no literals is a constant and
    spends no crosspoint."""
    terms = [t for t in cell.get("pterms", {}).values() if t]
    reg = cell.get("registered") or {}
    if reg.get("ptclk"):
        terms.append([(reg["ptclk"]["sig"], "N" if reg["ptclk"].get("invert") else "P")])
    if reg.get("ce"):
        terms.append(list(reg["ce"]["term"]))
    if reg.get("async_set"):
        s = reg["async_set"]
        terms.append([(s["sig"], "N" if s.get("active_low") else "P")])
    if cell.get("oe"):
        terms.append(list(cell["oe"]))
    return terms


def build(dev, design, placement, spec):
    """The report's content as plain data. `spec` is `pinsfile.load(...)` of
    the design's `.pins`."""
    mcs = dev._d["macrocells"]
    blk_of = {m: r["block"] for m, r in mcs.items()}
    blocks = sorted(dev._d["blocks"])
    pinmap = {pad: int(p) for pad, p in dev.pinmap.items()}
    specials = dev._d.get("specials", {})
    columns = set(placement.get("foldbacks", {}))

    def source(sig):
        """The array source a literal reads, or None for a foldback column
        (block-local, it takes no UIM input)."""
        if sig in columns:
            return None
        if sig in placement["inputs"]:
            return placement["inputs"][sig]
        if sig in placement["feedbacks"]:
            return placement["feedbacks"][sig]
        raise ReportError(f"literal {sig!r} is neither an input, a feedback "
                          f"nor a foldback column")

    cells = defaultdict(list)          # mc -> [(kind, name, detail)]
    pts = defaultdict(int)             # mc -> product terms carrying literals
    fanin = defaultdict(set)           # block -> array sources read there

    def spend(mc, terms):
        pts[mc] += len(terms)
        for t in terms:
            for sig, _ in t:
                src = source(sig)
                if src is not None:
                    fanin[blk_of[mc]].add(src)

    for kind in ("outputs", "nodes"):
        for name, cell in placement[kind].items():
            mc = cell["mc"]
            reg = cell.get("registered") or {}
            tags = []
            if reg:
                tags.append("latch" if reg.get("latch") else "register")
                if reg.get("gclk"):
                    tags.append(("~" if reg.get("clock_invert") else "") + reg["gclk"])
                if reg.get("ptclk"):
                    tags.append(f"PT clock {reg['ptclk']['sig']}")
                if reg.get("ce"):
                    tags.append("clock enable")
                if reg.get("async_reset"):
                    tags.append("GCLR")
                if reg.get("async_set"):
                    tags.append(f"async set {reg['async_set']['sig']}")
            else:
                tags.append("combinational")
            if cell.get("toggle"):
                tags.append("XOR toggle")
            if cell.get("invert"):
                tags.append("inverted")
            if cell.get("oe"):
                tags.append("tri-state (PT5)")
            if cell.get("oe_goe"):
                tags.append(f"tri-state ({cell['oe_goe']})")
            tags += list(cell.get("attrs", []))
            cells[mc].append(("output" if kind == "outputs" else "node", name,
                              ", ".join(tags)))
            spend(mc, _literal_terms(cell))
            for e in cell.get("expanders", []):
                cells[e["mc"]].append(("expander", name, f"cascade into {mc}"))
                spend(e["mc"], [t for t in e["pterms"].values() if t])
    for col, fb in placement.get("foldbacks", {}).items():
        cells[fb["mc"]].append(("foldback", col, "PT1 published on the FLB column"))
        spend(fb["mc"], [fb["pterm"]] if fb["pterm"] else [])

    # Pins, from the `.pins` (every role, clocks and clears included).
    signal_at = {}
    for r in spec.rows:
        if r.pin is not None and r.role != "test":
            signal_at[r.pin] = (r.signal, r.role)
    for r in spec.rows:
        if r.pin is None and r.role in ("out", "io"):
            cell = placement["outputs"].get(r.signal)
            pad = mcs[cell["mc"]].get("pad") if cell else None
            if pad in pinmap:
                signal_at[pinmap[pad]] = (r.signal, r.role + " (auto)")
    mc_of_pad = {r["pad"]: m for m, r in mcs.items() if r.get("pad")}
    special_of = {}
    for fn, pad in specials.items():
        if pad in pinmap:
            special_of.setdefault(pinmap[pad], []).append(fn)

    opts = placement.get("options", {}) or design.get("options", {})
    jtag = {pinmap[specials[j]]: j for j in ("TDI", "TMS", "TCK", "TDO")
            if specials.get(j) in pinmap}
    reserved = dict(jtag) if opts.get("jtag", "on") == "on" else {}
    for opt, fn in (("pd1", "PD1"), ("pd2", "PD2")):
        if opts.get(opt) == "on" and specials.get(fn) in pinmap:
            reserved[pinmap[specials[fn]]] = fn

    board = spec.board
    board_key, rail = defaultdict(list), {}
    if board is not None:
        for key, s in board.slots.items():
            if s.kind in ("gnd", "vcc"):
                for p in s.rail_pins:
                    rail[p] = s.kind.upper()
            elif s.tqfp is not None:
                board_key[s.tqfp].append(key + ("*" if s.kind == "osc" else ""))

    npins = max(max(pinmap.values()), max(rail) if rail else 0)
    pins = []
    for p in range(1, npins + 1):
        pad = next((k for k, v in pinmap.items() if v == p), None)
        sig, role = signal_at.get(p, (None, None))
        mc = mc_of_pad.get(pad)
        if pad is None:
            label, use = rail.get(p, "PWR"), "power" if p not in rail else rail[p].lower()
        elif sig is not None:
            label, use = sig, role
        elif p in reserved:
            label, use = reserved[p], "reserved (JTAG)" if reserved[p] in jtag.values() \
                else f"reserved ({reserved[p]} power-down)"
        else:
            label, use = "NC", "unused"
        driven_by = None
        if mc is not None:
            for kind, name, _ in cells.get(mc, []):
                if kind == "output":
                    driven_by = mc
        pins.append({"pin": p, "board": "/".join(board_key.get(p, [])) or None,
                     "pad": pad, "label": label, "use": use, "mc": driven_by,
                     "block": blk_of.get(mc) if mc else None,
                     "special": "/".join(special_of.get(p, [])) or None})

    # The same pins in the BOARD's numbering, one row per board pin, when the
    # `.pins` names a board. A rail row stands for all its device pins; the
    # oscillator row is the board's own driver, joined to its device pin.
    board_pins = []
    if board is not None:
        by_tqfp = {p["pin"]: p for p in pins}
        for key, sl in board.slots.items():
            if sl.kind in ("gnd", "vcc"):
                row = {"label": sl.kind.upper(), "use": sl.kind, "tqfp": None,
                       "mc": None, "block": None, "special": None}
            elif sl.kind == "osc":
                row = {"label": "OSC", "use": f"oscillator -> TQFP {sl.tqfp}",
                       "tqfp": sl.tqfp, "mc": None, "block": None, "special": None}
            else:
                p = by_tqfp[sl.tqfp]
                row = {"label": p["label"], "use": p["use"], "tqfp": sl.tqfp,
                       "mc": p["mc"], "block": p["block"], "special": p["special"]}
            board_pins.append({"key": key, **row})
        if all(r["key"].isdigit() for r in board_pins):
            board_pins.sort(key=lambda r: int(r["key"]))

    io_pads = {b: sorted(pinmap[mcs[m]["pad"]] for m in dev._d["blocks"][b]["macrocells"]
                         if mcs[m].get("pad") in pinmap) for b in blocks}
    used_pins = {p["pin"] for p in pins if p["use"] not in ("unused", "power", "gnd", "vcc")
                 and not p["use"].startswith("reserved")}
    dedicated = [pinmap[specials[f]] for f in ("CLK1", "CLK2", "OE1", "CLR")
                 if specials.get(f) in pinmap and not
                 any(mcs[m].get("pad") == specials[f] for m in mcs)]
    dedicated = sorted(set(dedicated))

    per_block = []
    for b in blocks:
        bm = dev._d["blocks"][b]["macrocells"]
        per_block.append({
            "block": b, "first": bm[0], "last": bm[-1],
            "macrocells": sum(1 for m in bm if m in cells), "of_mc": len(bm),
            "io": sum(1 for p in io_pads[b] if p in used_pins), "of_io": len(io_pads[b]),
            "foldbacks": sum(1 for m in bm for k, _, _ in cells.get(m, []) if k == "foldback"),
            "pts": sum(pts[m] for m in bm), "of_pts": PT_PER_MC * len(bm),
            "fanin": len(fanin[b]), "of_fanin": FANIN_PER_BLOCK,
            "cascades": sum(1 for m in bm for k, _, _ in cells.get(m, []) if k == "expander"),
        })

    regs = [(name, cell) for kind in ("outputs", "nodes")
            for name, cell in placement[kind].items() if cell.get("registered")]
    gnets = sorted({c["registered"]["gclk"] for _, c in regs if c["registered"].get("gclk")})
    if any(c["registered"].get("async_reset") for _, c in regs):
        gnets.append("GCLR")
    gnets += sorted(placement.get("goe", {}))
    totals = {
        "macrocells": len(cells), "of_mc": len(mcs),
        "flipflops": sum(1 for _, c in regs if not c["registered"].get("latch")),
        "latches": sum(1 for _, c in regs if c["registered"].get("latch")),
        "foldbacks": sum(r["foldbacks"] for r in per_block),
        "cascades": sum(r["cascades"] for r in per_block),
        "pts": sum(r["pts"] for r in per_block), "of_pts": PT_PER_MC * len(mcs),
        "io": sum(r["io"] for r in per_block), "of_io": sum(r["of_io"] for r in per_block),
        "dedicated": sum(1 for p in dedicated if p in used_pins), "of_dedicated": len(dedicated),
        "global_nets": gnets,
    }
    placement_rows = [{"mc": m, "block": blk_of[m],
                       "pin": pinmap.get(mcs[m].get("pad")),
                       "pts": pts[m], "roles": cells[m]}
                      for m in sorted(cells, key=lambda m: int(m[2:]))]
    return {"device": dev.name, "package": dev.package,
            "board": board.name if board else None, "options": dict(opts),
            "pins": pins, "board_pins": board_pins,
            "placement": placement_rows, "blocks": per_block,
            "totals": totals}


# ---- the text ---------------------------------------------------------------

def _pct(n, d):
    return f"{n}/{d} ({(100 * n) // d if d else 0}%)"


def _diagram(report):
    """The TQFP44 outline: pins 1-11 down the left, 12-22 along the bottom,
    23-33 up the right, 34-44 along the top (read right to left)."""
    by = {p["pin"]: p["label"] for p in report["pins"]}
    if len(by) != 44:
        return ["(no outline for a package that is not 44-pin)"]
    left, bottom = list(range(1, 12)), list(range(12, 23))
    right, top = list(range(33, 22, -1)), list(range(44, 33, -1))
    lw = max(len(by[p]) for p in left)
    rw = max(len(by[p]) for p in right)
    th = max(len(by[p]) for p in top)
    bh = max(len(by[p]) for p in bottom)
    # Column offsets are counted from the box's left edge ('|' or '+'), which
    # sits at column `lw`. Pin k's digits in a top/bottom row are at 3+3i and
    # 4+3i; its label sits over the second digit.
    ind = " " * lw
    inner = 36                                                 # between the edges
    col = lambda i: 3 * i + 4                                  # noqa: E731
    out = []
    for r in range(th):                                        # top labels, bottom-aligned
        row = [" "] * (inner + 2)
        for i, p in enumerate(top):
            lab = by[p]
            k = r - (th - len(lab))
            if k >= 0:
                row[col(i)] = lab[k]
        out.append(ind + "".join(row).rstrip())
    out.append(ind + "+" + "-" * inner + "+")
    out.append(ind + "|  " + " ".join(f"{p:2d}" for p in top) + "  |")
    title = {4: report["device"], 5: report["package"]}
    for i in range(11):
        mid = title.get(i, "").center(inner - 6)
        out.append(f"{by[left[i]]:>{lw}}|{left[i]:3d}{mid}{right[i]:>2d} |{by[right[i]]}")
    out.append(ind + "|  " + " ".join(f"{p:2d}" for p in bottom) + "  |")
    out.append(ind + "+" + "-" * inner + "+")
    for r in range(bh):                                        # bottom labels, top-aligned
        row = [" "] * (inner + 2)
        for i, p in enumerate(bottom):
            lab = by[p]
            if r < len(lab):
                row[col(i)] = lab[r]
        out.append(ind + "".join(row).rstrip())
    return out


def _dip_diagram(report):
    """The board as a DIP: pins 1..N/2 down the left, N/2+1..N up the right.
    None when the board's pins are not numbered 1..N (a named-pin board)."""
    rows = report["board_pins"]
    keys = [r["key"] for r in rows]
    if not keys or not all(k.isdigit() for k in keys):
        return None
    n = len(keys)
    if sorted(int(k) for k in keys) != list(range(1, n + 1)) or n % 2:
        return None
    by = {int(r["key"]): r["label"] for r in rows}
    half = n // 2
    lw = max(len(by[i]) for i in range(1, half + 1))
    inner = 15
    ind = " " * (lw + 2)
    title = {half // 2 - 1: report["device"], half // 2: report["board"] or "",
             half // 2 + 1: f"DIP-{n}"}
    out = [ind + "+" + "-" * 7 + "u" + "-" * 7 + "+"]
    for i in range(half):
        l, r = i + 1, n - i
        out.append(f"{by[l]:>{lw}} -|{l:<3}{title.get(i, ''):^9}{r:>3}|- {by[r]}")
    out.append(ind + "+" + "-" * inner + "+")
    return out


def render(report, top):
    L = []
    t = report["totals"]
    L.append(f"atf-fit fit report: {top}")
    L.append(f"device {report['device']} / {report['package']}"
             + (f", board `{report['board']}`" if report["board"] else ""))
    opts = report["options"]
    shown = [f"{k}={v}" for k, v in sorted(opts.items())]
    shown += [f"{k}={v} (default)" for k, v in sorted(DEVICE_OPTION_DEFAULT.items())
              if k not in opts]
    L.append("options: " + (", ".join(shown) or "all at their defaults"))
    L.append(f"uses {_pct(t['macrocells'], t['of_mc'])} of the macrocells, "
             f"{_pct(t['pts'], t['of_pts'])} of the product terms")
    L.append("")
    L.append("== Pinout " + "=" * 60)
    L.append("")
    dip = _dip_diagram(report)
    if dip is not None:
        # On a board, the board is what gets wired and counted: draw it, in its
        # own pin numbers, and list the pins in that order.
        L += ["  " + s for s in dip]
        L.append("")
        L.append("  NC = unused I/O, not driven by this fit.  OSC = the board's oscillator.")
        L.append("")
        L.append(f"  {report['board']:>8}  {'TQFP':>4}  {'signal':<16} {'use':<22} {'MC':<5} blk  special")
        for p in report["board_pins"]:
            L.append(f"  {p['key']:>8}  {p['tqfp'] or '':>4}  {p['label']:<16} {p['use']:<22} "
                     f"{p['mc'] or '':<5} {p['block'] or '':<4} {p['special'] or ''}".rstrip())
    else:
        L += ["  " + s for s in _diagram(report)]
        L.append("")
        L.append("  NC = unused I/O, not driven by this fit.  PWR = a supply pin the device")
        L.append("  database does not name; a `board` line in the .pins labels it VCC/GND.")
        L.append("")
        bk = report["board"]
        L.append(f"  {'pin':>4}  " + (f"{bk:>8}  " if bk else "")
                 + f"{'signal':<16} {'use':<18} {'MC':<5} blk  special")
        for p in report["pins"]:
            L.append(f"  {p['pin']:>4}  " + (f"{p['board'] or '':>8}  " if bk else "")
                     + f"{p['label']:<16} {p['use']:<18} {p['mc'] or '':<5} "
                     f"{p['block'] or '':<4} {p['special'] or ''}".rstrip())
    L.append("")
    L.append("== Placement " + "=" * 57)
    L.append("")
    L.append(f"  {'MC':<5} blk  {'pin':<6} PTs  holds")
    for r in report["placement"]:
        first = True
        for kind, name, detail in r["roles"]:
            lead = (f"  {r['mc']:<5} {r['block']:<4} "
                    f"{('pin ' + str(r['pin'])) if r['pin'] else 'buried':<6} "
                    f"{r['pts']:>3}  ") if first else " " * 26
            L.append(f"{lead}{kind} {name}" + (f"  [{detail}]" if detail else ""))
            first = False
    L.append("")
    L.append("== Per block " + "=" * 57)
    L.append("")
    L.append(f"  {'block':<14} {'macrocells':<12} {'I/O pads':<11} {'foldbacks':<11} "
             f"{'product terms':<14} {'UIM fan-in':<12} cascades")
    for b in report["blocks"]:
        L.append(f"  {b['block'] + ': ' + b['first'] + '-' + b['last']:<14} "
                 f"{_pct(b['macrocells'], b['of_mc']):<12} {_pct(b['io'], b['of_io']):<11} "
                 f"{_pct(b['foldbacks'], b['of_mc']):<11} {_pct(b['pts'], b['of_pts']):<14} "
                 f"{_pct(b['fanin'], b['of_fanin']):<12} {b['cascades']}")
    L.append("")
    L.append("== Totals " + "=" * 60)
    L.append("")
    L.append(f"  macrocells used          {_pct(t['macrocells'], t['of_mc'])}")
    L.append(f"  flip-flops               {t['flipflops']}")
    L.append(f"  latches                  {t['latches']}")
    L.append(f"  foldback publishers      {t['foldbacks']}")
    L.append(f"  cascade expanders        {t['cascades']}")
    L.append(f"  product terms            {_pct(t['pts'], t['of_pts'])}")
    L.append(f"  I/O pads used            {_pct(t['io'], t['of_io'])}")
    L.append(f"  dedicated inputs used    {_pct(t['dedicated'], t['of_dedicated'])}")
    L.append(f"  global nets              {', '.join(t['global_nets']) or 'none'}")
    L.append("")
    L.append("  A product term counts when it carries at least one literal; fan-in is")
    L.append("  the distinct array sources a block's terms read (foldback columns are")
    L.append("  block-local and take none).")
    return "\n".join(L) + "\n"
