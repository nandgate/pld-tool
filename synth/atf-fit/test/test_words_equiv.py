#!/usr/bin/env python3
# suite: host
# (test/suite.py runs this gate on the host: it drives the container itself.)
"""Formal equivalence check for ``words.py``, via a Yosys miter + SAT proof.

``test_words.py`` is the durable gate — oracle-free, container-free, and it runs
everywhere. This script is the stronger one-shot companion: it proves the
rewrite exact for **all** inputs rather than for a random sample, using a SAT
engine that is not mine.

Tri-state is not SAT-modellable, so both sides get the same purely-JSON surgery
first: each pad's tri-state driver is deleted and replaced by two ordinary
outputs, ``<bit>$d`` (the data) and ``<bit>$e`` (the output-enable), while the
pad's own bits become plain inputs (which is what they already are to the array —
a pad is read back). That makes the OE a *checked* output rather than something
the comparison quietly drops.

Needs the running ``yosys-dev`` container, and FAILS without it: a gate that
could not check anything has not passed (``test_needs_container.py``). Run:
``python3 test/test_words_equiv.py``.
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from words import elaborate                              # noqa: E402
sys.path.insert(0, str(HERE))
import repo_projects                                     # noqa: E402

REPO = ROOT.parent.parent
TRIBUF = ("$tribuf", "$_TBUF_")
REGISTERS = ("$dff", "$adff", "$dffe", "$adffe")
LATCHES = ("$dlatch",)


def word_netlists():
    """Every word-level netlist in the repo: the fitter's own fixtures plus each
    project's ``build/``, wherever the project sits (``repo_projects``: a project
    missing one is an error, not a smaller pass). Both are produced by
    ``synth_word.ys``."""
    return (repo_projects.fixtures(".word.json")
            + repo_projects.outputs(".word.json", REPO))


def _u32(n):
    return format(n, "032b")


def untristate(mod):
    """Replace every tri-state driver with a data output and an OE output.

    Both netlists are cut the same way and the new ports are named after the pad
    *bit number*, which ``words.py`` preserves — so the two sides line up without
    either having to know the other's cell names.
    """
    mod = json.loads(json.dumps(mod))
    pads = {}
    for name in [n for n, c in mod["cells"].items() if c["type"] in TRIBUF]:
        c = mod["cells"].pop(name)
        en = c["connections"]["EN" if c["type"] == "$tribuf" else "E"]
        for i, y in enumerate(c["connections"]["Y"]):
            pads[y] = (c["connections"]["A"][i], en[0] if len(en) == 1 else en[i])
    for pn, p in mod["ports"].items():
        if p["direction"] == "inout":
            p["direction"] = "input"                 # the pad, read back
    for y, (data, en) in sorted(pads.items()):
        for suffix, net in (("d", data), ("e", en)):
            mod["ports"][f"pad{y}${suffix}"] = {"direction": "output",
                                                "bits": [net]}
    return mod


def _free_bit(mod):
    """The lowest net number not already used anywhere in ``mod``."""
    return max([0] + [b for cc in mod["cells"].values()
                      for bits in cc["connections"].values()
                      for b in bits if isinstance(b, int)]
               + [b for p in mod["ports"].values() for b in p["bits"]
                  if isinstance(b, int)]) + 1


def unregister(mod):
    """Cut every flip-flop, turning the check combinational.

    ``words.py`` never retimes and never re-encodes state — each register keeps
    its own net — so the property to prove is that the **next-state function** of
    every register, and every output, is unchanged. Cutting the flops states
    exactly that and needs no induction: each ``Q`` becomes an input ``q<bit>``
    and each next state an output ``q<bit>$d``.

    A word-level clock enable is spelled out here as the `$mux` its definition
    calls for (`$adffe` is "``EN ? D : Q``"), so the comparison is against the
    cell's semantics rather than against ``words.py``'s folding of them. The
    async-reset wiring drops out of this check; ``test_words.check_structure``
    covers it, cell by cell.

    **Transparent latches are cut here too, and they have to be.** Yosys's SAT
    pass cannot import a `$_DLATCH_P_` at all — leaving one in the miter is not a
    weaker proof, it is no proof, and the gate reports it as a tooling failure.
    Cut, a latch states the same property as a register: `Q` becomes an input and
    `EN ? D : Q` an output. That is also the one place the two sides are allowed
    to look different — the gold `$dlatch` folds nothing and neither does the
    emitted cell, so proving the FOLDED expressions equal is what shows
    ``words.py`` left the hold to the hardware without changing the function.
    """
    mod = json.loads(json.dumps(mod))
    serial = 0
    for name in [n for n, c in mod["cells"].items()
                 if c["type"] in REGISTERS or c["type"] in LATCHES
                 or c["type"].startswith(("$_DFF", "$_DLATCH"))]:
        c = mod["cells"].pop(name)
        q = c["connections"]["Q"]
        d = c["connections"]["D"]
        # A latch's gate: `EN` on the word-level `$dlatch`, `E` on the emitted
        # `$_DLATCH_P_` (yosys's own port name for it). Same function either way.
        if c["type"] in LATCHES or c["type"].startswith("$_DLATCH"):
            gate_port = "EN" if c["type"] in LATCHES else "E"
            en_pol = int(c["parameters"].get("EN_POLARITY", "1"), 2)
            free = _free_bit(mod)
            nxt = list(range(free, free + len(q)))
            serial += 1
            mod["cells"][f"$lat${serial}"] = {
                "hide_name": 1, "type": "$mux",
                "parameters": {"WIDTH": _u32(len(q))}, "attributes": {},
                "port_directions": {"A": "input", "B": "input",
                                    "S": "input", "Y": "output"},
                "connections": {"A": list(q) if en_pol else list(d),
                                "B": list(d) if en_pol else list(q),
                                "S": list(c["connections"][gate_port]),
                                "Y": nxt}}
            d = nxt
        # A gate-level `$_DFFE_*` (what `words.py` emits for an enabled register)
        # gates its capture on `E`, so its next state is `E ? D : Q` — NOT `D`.
        # Falling through to `D` here left the `E` net's POLARITY unproven by
        # this miter, and `test_words.check_structure` only asserts that the port
        # exists, so both gates would be blind to an inverted enable (a register
        # frozen in the co-simulation reference). Modelling it here is what makes
        # the enable's sense a proved property rather than an assumption.
        if c["type"].startswith("$_DFFE_") and "E" in c["connections"]:
            free = _free_bit(mod)
            nxt = list(range(free, free + len(q)))
            serial += 1
            mod["cells"][f"$gen${serial}"] = {
                "hide_name": 1, "type": "$mux",
                "parameters": {"WIDTH": _u32(len(q))}, "attributes": {},
                "port_directions": {"A": "input", "B": "input",
                                    "S": "input", "Y": "output"},
                "connections": {"A": list(q), "B": list(d),
                                "S": list(c["connections"]["E"]),
                                "Y": nxt}}
            d = nxt
        if c["type"] in ("$dffe", "$adffe"):
            # `$mux` is `Y = S ? B : A`. With an active-HIGH enable the cell
            # means `EN ? D : Q`, so A=Q, B=D. An active-LOW enable (which is
            # what `else if (!RD)` elaborates to) means `EN ? Q : D` - the same
            # mux with A and B exchanged. Asserting the polarity away instead
            # would leave every active-low-enabled design silently unproven.
            en_pol = int(c["parameters"].get("EN_POLARITY", "1"), 2)
            free = _free_bit(mod)
            nxt = list(range(free, free + len(q)))
            serial += 1
            mod["cells"][f"$en${serial}"] = {
                "hide_name": 1, "type": "$mux",
                "parameters": {"WIDTH": _u32(len(q))}, "attributes": {},
                "port_directions": {"A": "input", "B": "input",
                                    "S": "input", "Y": "output"},
                "connections": {"A": list(q) if en_pol else list(d),
                                "B": list(d) if en_pol else list(q),
                                "S": list(c["connections"]["EN"]),
                                "Y": nxt}}
            d = nxt
        for i, b in enumerate(q):
            mod["ports"][f"q{b}"] = {"direction": "input", "bits": [b]}
            mod["ports"][f"q{b}$d"] = {"direction": "output", "bits": [d[i]]}
    return mod


def _write(path, name, mod):
    path.write_text(json.dumps({"creator": "atf-fit equiv",
                                "modules": {name: mod}}, indent=1))


def check(word_json, workdir):
    name, gate = elaborate(word_json)
    gold = [m for m in json.load(open(word_json))["modules"].values()
            if "blackbox" not in m.get("attributes", {})][0]
    g, w = workdir / "equiv_gold.json", workdir / "equiv_gate.json"
    _write(g, name, unregister(untristate(gold)))
    _write(w, name, unregister(untristate(gate)))
    rel_g, rel_w = g.relative_to(REPO), w.relative_to(REPO)
    script = f"""
read_json /share/{rel_g}; design -save G; design -reset
read_json /share/{rel_w}; design -save W; design -reset
design -copy-from G -as gold {name}
design -copy-from W -as gate {name}
miter -equiv -flatten -make_outputs gold gate miter
hierarchy -top miter
sat -verify -prove trigger 0 miter
"""
    ys = workdir / "equiv.ys"
    ys.write_text(script)
    r = subprocess.run(["docker", "exec", "yosys-dev", "bash", "-lc",
                        f"yosys -s /share/{ys.relative_to(REPO)}"],
                       capture_output=True, text=True)
    return r


def main():
    try:
        probe = subprocess.run(["docker", "exec", "yosys-dev", "true"],
                               capture_output=True).returncode
    except OSError:                     # no docker at all (inside the container)
        probe = 1
    if probe != 0:
        print("FAIL  the yosys-dev container is not running, so nothing was "
              "proved.\n      Start it (./docker/yosys.sh start) and run this "
              "on the host; test_words.py is the portable gate.")
        return 1
    # Scratch in the fitter's own build/ (git-ignored, inside the /share mount),
    # not in a project that may move.
    work = ROOT / "build" / "words_equiv"
    work.mkdir(parents=True, exist_ok=True)
    targets = word_netlists()
    failures = 0
    for t in targets:
        r = check(t, work)
        # Distinguish "the SAT engine ran and found a counterexample" from "the
        # engine never got that far" (a docker hiccup, a missing file). Reporting
        # a transient as NOT EQUIVALENT would be badly misleading, so retry once
        # and label it as an error rather than a proof failure.
        if "Solving problem with" not in r.stdout:
            r = check(t, work)
            if "Solving problem with" not in r.stdout:
                failures += 1
                print(f"  ERR  {t.stem}: yosys did not reach the SAT solve "
                      f"(rc={r.returncode}) — this is a tooling failure, "
                      f"NOT a proof that the netlists differ")
                print("      " + "\n      ".join(
                    (r.stdout + r.stderr).strip().splitlines()[-8:]))
                continue
        size = [l for l in r.stdout.splitlines() if "Solving problem with" in l]
        if r.returncode == 0 and "no model found" in r.stdout:
            print(f"  ok  {t.stem:22s} proved equivalent "
                  f"({size[-1].split('with')[-1].strip().rstrip('.') if size else '?'})")
        else:
            failures += 1
            print(f"  FAIL {t.stem}")
            print("      " + "\n      ".join(
                (r.stdout + r.stderr).strip().splitlines()[-12:]))
    print("FAIL" if failures else "PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
