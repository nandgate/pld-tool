#!/usr/bin/env python3
"""Gate for the fit report (`fitreport.py`).

The report is built from the PLACEMENT -- what the fitter intended. This gate
counts the same things out of the FUSES, independently, and requires the two to
agree on every fixture in `designs/` that fits:

  * macrocells used: a cell whose product-term rows differ from the erased
    template, or whose driver is on to a bonded pin. (Cells the assembler
    configures only to read an input pad, or parks on a JTAG pad, touch config
    fuses and no product term; they are not "used", and the report agrees.)
  * product terms, per macrocell: rows carrying at least one literal (a 0 and a
    1 in the row);
  * UIM fan-in per block: switches whose selection differs from the template;
  * foldback publishers (`pt1_mux=flb`), cascade expanders (`cas_mux=sum` on a
    cell that carries a term), flip-flops and latches;
  * driven pins: bonded pads whose `oe_mux` is not GND.

Then the report's own mutations, each of which must be caught: the placement
loses a foldback, loses an expander, gains a literal; and the fuses lose a
product term. A report that agrees with a decode it was never compared with
proves nothing.

Needs z3 (the container). Run: ``python3 test/test_fitreport.py``.
"""

import copy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "atf15xx"))

import fitreport                                          # noqa: E402
import jesd                                               # noqa: E402
import pinsfile                                           # noqa: E402
from model import Device, extract_field                   # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route, PlaceRouteUnsat       # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from verify import _is_registered, _is_latch               # noqa: E402

DESIGNS = ROOT / "designs"
TEMPLATE = jesd.read_jed((ROOT / "templates" / "ATF1504AS.jed").read_bytes())[0]


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def decode(dev, fuses):
    """The report's numbers, counted from the fuses alone."""
    mcs = dev._d["macrocells"]
    pins = dev.pinmap

    def val(mc, key):
        f = mcs[mc][key]
        return dev.value_name(f, extract_field(fuses, f))

    pts, used, driven = {}, set(), set()
    for m, r in mcs.items():
        n = sum(1 for a, b in r["pterm_ranges"].values()
                if 0 in fuses[a:b] and 1 in fuses[a:b])
        changed = any(fuses[a:b] != TEMPLATE[a:b] for a, b in r["pterm_ranges"].values())
        drives = r.get("pad") in pins and isinstance(r.get("oe_mux"), dict) \
            and val(m, "oe_mux") != "GND"
        if drives:
            driven.add(int(pins[r["pad"]]))
        if changed or drives:
            used.add(m)
        pts[m] = n
    fanin = {}
    for b, blk in dev._d["blocks"].items():
        fanin[b] = sum(1 for sw in blk["switches"]
                       if extract_field(fuses, dev._d["switches"][sw]["mux"])
                       != extract_field(TEMPLATE, dev._d["switches"][sw]["mux"]))
    return {
        "used": used, "pts": pts, "fanin": fanin, "driven": driven,
        "foldbacks": {m for m in mcs if val(m, "pt1_mux") == "flb"},
        # `cas_mux=sum` alone is not an expander: `INPUT_PAD_CONFIG`
        # (assemble.py) writes it into every input-pad cell, which has no product
        # term, so what it puts on the chain is a constant 0. An expander is a
        # cell on the chain that carries a term.
        "expanders": {m for m in mcs if val(m, "cas_mux") == "sum" and pts[m]},
        "flipflops": sum(1 for m in mcs if _is_registered(dev, fuses, m)
                         and not _is_latch(dev, fuses, m)),
        "latches": sum(1 for m in mcs if _is_latch(dev, fuses, m)),
    }


def compare(dev, rep, dec):
    """Every disagreement between the report and the decode, as strings."""
    bad = []
    rows = {r["mc"]: r for r in rep["placement"]}
    if set(rows) != dec["used"]:
        bad.append(f"macrocells: report-only {sorted(set(rows) - dec['used'])}, "
                   f"fuses-only {sorted(dec['used'] - set(rows))}")
    for m in dev._d["macrocells"]:
        want = dec["pts"][m]
        got = rows[m]["pts"] if m in rows else 0
        if got != want:
            bad.append(f"{m}: report {got} PTs, fuses {want}")
    for b in rep["blocks"]:
        if b["fanin"] != dec["fanin"][b["block"]]:
            bad.append(f"block {b['block']}: report fan-in {b['fanin']}, "
                       f"fuses {dec['fanin'][b['block']]}")
    kinds = {k: {r["mc"] for r in rep["placement"] for kk, _, _ in r["roles"] if kk == k}
             for k in ("foldback", "expander")}
    if kinds["foldback"] != dec["foldbacks"]:
        bad.append(f"foldbacks: report {sorted(kinds['foldback'])}, fuses {sorted(dec['foldbacks'])}")
    if kinds["expander"] != dec["expanders"]:
        bad.append(f"expanders: report {sorted(kinds['expander'])}, fuses {sorted(dec['expanders'])}")
    t = rep["totals"]
    for k in ("flipflops", "latches"):
        if t[k] != dec[k]:
            bad.append(f"{k}: report {t[k]}, fuses {dec[k]}")
    rep_driven = {p["pin"] for p in rep["pins"] if p["mc"]}
    if rep_driven != dec["driven"]:
        bad.append(f"driven pins: report {sorted(rep_driven)}, fuses {sorted(dec['driven'])}")
    if t["pts"] != sum(dec["pts"].values()):
        bad.append(f"total PTs: report {t['pts']}, fuses {sum(dec['pts'].values())}")
    return bad


def fixtures():
    for d in sorted(DESIGNS.iterdir()):
        net = d / f"{d.name}.sop.json"
        if not net.exists():
            net = d / f"{d.name}.words.json"
        pins = d / f"{d.name}.pins"
        if net.exists() and pins.exists():
            yield d.name, net, pins


def main():
    dev = Device("ATF1504AS")
    ok = True
    kept = {}

    print("A. the report agrees with the fuses on every fixture that fits")
    seen = {"foldback": 0, "expander": 0, "latch": 0, "tri": 0, "buried": 0}
    for name, net, pins in fixtures():
        design = pack(str(net), str(pins))
        try:
            pl = place_and_route(dev, design)
        except PlaceRouteUnsat:
            print(f"  [--] {name}: does not fit with defaults (not a report question)")
            continue
        fuses = assemble_logic(dev, pl)
        spec = pinsfile.load(str(pins))
        rep = fitreport.build(dev, design, pl, spec)
        fitreport.render(rep, name)                       # must not throw
        bad = compare(dev, rep, decode(dev, fuses))
        roles = [k for r in rep["placement"] for k, _, _ in r["roles"]]
        seen["foldback"] += roles.count("foldback")
        seen["expander"] += roles.count("expander")
        seen["latch"] += rep["totals"]["latches"]
        seen["buried"] += roles.count("node")
        seen["tri"] += sum("tri-state" in d for r in rep["placement"] for _, _, d in r["roles"])
        ok &= check(not bad, f"{name}: {rep['totals']['macrocells']} MCs, "
                             f"{rep['totals']['pts']} PTs" + (f"  {bad[:3]}" if bad else ""))
        kept[name] = (design, pl, fuses, spec)
    ok &= check(all(v > 0 for v in seen.values()),
                f"the fixtures exercise every kind the report counts {seen}")

    print("B. a report that drifts from the fuses is caught")
    name = next(n for n, (_, pl, _, _) in kept.items() if pl.get("foldbacks"))
    design, pl, fuses, spec = kept[name]
    dec = decode(dev, fuses)
    lost = copy.deepcopy(pl)
    lost["foldbacks"].pop(next(iter(lost["foldbacks"])))
    lost_ref = {c for c in pl["foldbacks"]} - set(lost["foldbacks"])
    # the column's readers still name it; drop those literals too, as a
    # placement that never published it would
    for kind in ("outputs", "nodes"):
        for cell in lost[kind].values():
            for pt, t in cell["pterms"].items():
                cell["pterms"][pt] = [(s, p) for s, p in t if s not in lost_ref]
    bad = compare(dev, fitreport.build(dev, design, lost, spec), dec)
    ok &= check(bool(bad), f"{name} without a foldback publisher: {bad[:2]}")

    name = next(n for n, (_, pl, _, _) in kept.items()
                if any(c["expanders"] for c in pl["outputs"].values()))
    design, pl, fuses, spec = kept[name]
    lost = copy.deepcopy(pl)
    cell = next(c for c in lost["outputs"].values() if c["expanders"])
    cell["expanders"].pop()
    bad = compare(dev, fitreport.build(dev, design, lost, spec), decode(dev, fuses))
    ok &= check(bool(bad), f"{name} without a cascade expander: {bad[:2]}")

    name = "gate2"
    design, pl, fuses, spec = kept[name]
    more = copy.deepcopy(pl)
    cell = more["outputs"]["y"]
    pt = next(iter(cell["pterms"]))
    cell["pterms"]["PT2" if pt != "PT2" else "PT3"] = [("a", "N")]
    bad = compare(dev, fitreport.build(dev, design, more, spec), decode(dev, fuses))
    ok &= check(bool(bad), f"{name} with an extra product term in the placement: {bad[:2]}")

    broken = list(fuses)
    a, b = dev._d["macrocells"][pl["outputs"]["y"]["mc"]]["pterm_ranges"][pt]
    broken[a:b] = TEMPLATE[a:b]
    bad = compare(dev, fitreport.build(dev, design, pl, spec), decode(dev, broken))
    ok &= check(bool(bad), f"{name} with its product term erased from the fuses: {bad[:2]}")

    print("C. the rendered report")
    design, pl, fuses, spec = kept["tri25"]
    rep = fitreport.build(dev, design, pl, spec)
    text = fitreport.render(rep, "tri25")
    ok &= check(all(s in text for s in ("== Pinout", "== Placement", "== Per block", "== Totals")),
                "all four sections are present")
    row = next(p for p in rep["pins"] if p["pin"] == 25)
    ok &= check(row["label"] == "y" and row["use"] == "out" and row["mc"] == "MC46",
                f"pin 25 is y, an output driven by MC46 ({row})")
    ok &= check("25 |y" in text, "the outline shows y at pin 25")
    supply = [p["label"] for p in rep["pins"] if p["pad"] is None]
    ok &= check(len(supply) == 8 and set(supply) == {"PWR"},
                f"no board line: the 8 supply pins are PWR, not a guessed VCC/GND {set(supply)}")

    # The same gate2 fit, its .pins written in breakout DIP numbers.
    import tempfile
    design, pl, fuses, _ = kept["gate2"]
    with tempfile.TemporaryDirectory() as td:
        bp = Path(td) / "gate2.pins"
        bp.write_text("board breakout\na  8  in\nb  9  in\ny  7  out\n")
        rep = fitreport.build(dev, design, pl, pinsfile.load(str(bp)))
    by = {p["pin"]: p for p in rep["pins"]}
    ok &= check(by[44]["board"] == "7" and by[44]["label"] == "y",
                f"TQFP 44 carries its DIP number, 7 ({by[44]['board']})")
    ok &= check(by[4]["label"] == "GND" and by[9]["label"] == "VCC",
                f"the board map names the rails (4 {by[4]['label']}, 9 {by[9]['label']})")
    ok &= check(by[37]["board"] == "38/39*",
                f"TQFP 37 shows both DIP pins it reaches, the oscillator starred ({by[37]['board']})")
    dip = {int(r["key"]): r for r in rep["board_pins"]}
    ok &= check(sorted(dip) == list(range(1, 41)), "one board row per DIP pin, 1-40")
    ok &= check(dip[7]["label"] == "y" and dip[7]["tqfp"] == 44 and bool(dip[7]["mc"]),
                f"DIP 7 is y, TQFP 44, driven ({dip[7]})")
    ok &= check([dip[k]["label"] for k in (20, 37, 40, 39)] == ["GND", "GND", "VCC", "OSC"],
                "DIP 20/37 GND, 40 VCC, 39 the oscillator")
    text = fitreport.render(rep, "gate2")
    ok &= check("y -|7 " in text and "+-------u-------+" in text,
                "with a board, the outline drawn is the DIP-40, y at pin 7")
    ok &= check("44 43 42" not in text, "...and not the TQFP44")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
