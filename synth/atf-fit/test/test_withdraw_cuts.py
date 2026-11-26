#!/usr/bin/env python3
"""Gate: `_withdraw_free_cuts` hands back a macrocell without changing the logic.

The pass deletes a buried single-term cell and substitutes its cube into the
terms that read it. Substituting a definition is exact by construction, so what
this gate tests is the IMPLEMENTATION — four rewrites, each of which could
silently change the function or wrongly refuse:

  * withdraw only when every reader is POSITIVE (a negated reader wants the
    cube's complement, an OR, which distributes and multiplies the term);
  * drop a term the substituted cube contradicts (it is identically 0);
  * drop a term the substitution turned into a duplicate;
  * refuse a node whose literals a foldback publisher carries.

**This gate is driven by SYNTHETIC designs, and that is deliberate.** Of the
real designs in this tree the pass fires on exactly ONE — `tests/spichip`. A gate
pointed at the others passes vacuously and proves nothing. Every case below
therefore asserts what the pass DID, not merely that nothing broke.

Equivalence is checked exhaustively over the design's real support, with every
REGISTERED cell treated as a state variable (its cover is a D input, not a value
it can be substituted for) so a counter's self-reference is not a loop.

Run: ``python3 test/test_withdraw_cuts.py``  (no container, no z3)
"""

import copy
import sys
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import pack as P                                          # noqa: E402

ok = True


def check(cond, msg, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'OK' if cond else 'XX'}] {msg}{('  — ' + detail) if detail else ''}")


def cell(cover, registered=False, pin=None):
    return {"cover": [sorted(t) for t in cover], "invert": False, "toggle": False,
            "registered": {"clock_pin": 40} if registered else None,
            **({"pin": pin, "oe": None} if pin is not None else {})}


def design_of(outputs, nodes, foldbacks=None):
    return {"inputs": {}, "outputs": outputs, "nodes": nodes,
            "foldbacks": foldbacks or {}}


def free_signals(d):
    """Signals a cover reads that nothing in the design drives combinationally.
    Registered cells count as free: their cover is a NEXT-state, not a value."""
    cells = P._cell_specs(d)
    read = {l[0] for s in cells.values() for t in s["cover"] for l in map(tuple, t)}
    comb = {n for n, s in cells.items() if not s.get("registered")}
    regs = {n for n, s in cells.items() if s.get("registered")}
    return sorted(((read - comb) - set(d.get("foldbacks", {}))) | regs)


def evaluate(d, env):
    """{cell: value of its cover} — the D input for a register, the output for
    combinational logic. Foldback columns resolve to the OR of their flips."""
    cells = P._cell_specs(d)
    fbs = d.get("foldbacks", {})
    memo = dict(env)

    def val(sig):
        if sig in memo:
            return memo[sig]
        if sig in fbs:
            v = int(any(val(s) != (1 if p == "P" else 0) for s, p in fbs[sig]["term"]))
        else:
            v = int(any(all(val(s) == (1 if p == "P" else 0)
                            for s, p in map(tuple, t))
                        for t in cells[sig]["cover"]))
        memo[sig] = v
        return v

    return {c: int(any(all(val(s) == (1 if p == "P" else 0)
                           for s, p in map(tuple, t))
                       for t in cells[c]["cover"])) for c in cells}


def equivalent(a, b, label):
    """Exhaustive over the shared support; every surviving cell must agree."""
    sup = free_signals(a)
    check(sup == free_signals(b), f"{label}: support unchanged",
          f"{sup} vs {free_signals(b)}")
    common = sorted(set(P._cell_specs(a)) & set(P._cell_specs(b)))
    bad = 0
    for bits in product((0, 1), repeat=len(sup)):
        env = dict(zip(sup, bits))
        va, vb = evaluate(a, env), evaluate(b, env)
        if any(va[c] != vb[c] for c in common):
            bad += 1
    check(bad == 0, f"{label}: all {2**len(sup)} input vectors agree "
                    f"on all {len(common)} surviving cells", f"{bad} disagreed")


def no_dangling(d, names, label):
    """The invariant that a simulation-only check MISSES. A withdrawn name must
    survive NOWHERE — not in a cover, not in a PT5 output-enable, not in a PT4
    clock-enable term, not in `async_set`, not in a foldback cube. A pass that
    looked only at covers would leave a clock-enable term naming a deleted cell,
    and every simulator that resolves an unknown signal to 0 would quietly report
    the register as held."""
    refs = []
    for c, sp in P._cell_specs(d).items():
        for t in sp["cover"]:
            refs += [f"{c}.cover" for l in map(tuple, t) if l[0] in names]
        if sp.get("oe"):
            refs += [f"{c}.oe" for l in map(tuple, sp["oe"]) if l[0] in names]
        reg = sp.get("registered") or {}
        if reg.get("ce"):
            refs += [f"{c}.ce" for l in map(tuple, reg["ce"]["term"])
                     if l[0] in names]
        if reg.get("async_set") and reg["async_set"]["sig"] in names:
            refs.append(f"{c}.async_set")
    for k, v in d.get("foldbacks", {}).items():
        refs += [f"{k}.term" for sig, _p in v["term"] if sig in names]
    check(not refs, f"{label}: no dangling reference to {sorted(names)}",
          ", ".join(sorted(set(refs))))


L = lambda s, p="P": (s, p)

# --- 1. the common shape: 1-term node, several positive readers --------------
print("positive-only readers (must withdraw):")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("a")], [L("b"), L("c")]], pin=42),
             "Y1": cell([[L("n"), L("d")]], pin=43)},
    nodes={"n": cell([[L("s0"), L("s1")]])})
d2 = copy.deepcopy(d)
got = P._withdraw_free_cuts(d2)
check(got == ["n"], "withdrew the single-term node", str(got))
check("n" not in P._cell_specs(d2), "the cell is gone")
no_dangling(d2, {"n"}, "positive-only")
check(all(len(s["cover"]) == len(P._cell_specs(d)[c]["cover"])
          for c, s in P._cell_specs(d2).items()),
      "no reader gained a product term")
equivalent(d, d2, "positive-only")

# --- 2. a negated reader must block it ---------------------------------------
print("a negated reader (must refuse):")
d = design_of(
    outputs={"Y0": cell([[L("n", "N"), L("a")]], pin=42),
             "Y1": cell([[L("n"), L("d")]], pin=43)},
    nodes={"n": cell([[L("s0"), L("s1")]])})
d2 = copy.deepcopy(d)
got = P._withdraw_free_cuts(d2)
check(got == [], "refused: substituting a negated cube distributes", str(got))
check("n" in P._cell_specs(d2), "the cell survives")

# --- 3. a multi-term node must be left alone ---------------------------------
print("a two-term node (must refuse — inlining it really would cost terms):")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("a")]], pin=42)},
    nodes={"n": cell([[L("s0")], [L("s1")]])})
d2 = copy.deepcopy(d)
check(P._withdraw_free_cuts(d2) == [], "refused")

# --- 4. a node a foldback publishes must be left alone ------------------------
print("a node carried by a foldback publisher (must refuse):")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("a")]], pin=42),
             "Y1": cell([[L("fb$0"), L("b")]], pin=43)},
    nodes={"n": cell([[L("s0"), L("s1")]])},
    foldbacks={"fb$0": {"term": [("n", "N"), ("z", "N")]}})
d2 = copy.deepcopy(d)
check(P._withdraw_free_cuts(d2) == [], "refused")

# --- 5. the substituted cube contradicts a term -------------------------------
print("substitution makes a term identically 0 (must drop that term):")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("s0", "N")], [L("n"), L("a")]], pin=42),
             "Y1": cell([[L("n"), L("b")]], pin=43)},
    nodes={"n": cell([[L("s0"), L("s1")]])})
d2 = copy.deepcopy(d)
got = P._withdraw_free_cuts(d2)
check(got == ["n"], "withdrew", str(got))
check(len(d2["outputs"]["Y0"]["cover"]) == 1,
      "the contradictory term was dropped, not emitted as a dead PT row",
      f"{d2['outputs']['Y0']['cover']}")
equivalent(d, d2, "contradiction")

# --- 6. substitution makes two terms identical --------------------------------
print("substitution makes two terms duplicates (must keep one):")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("s0")], [L("n"), L("s1")]], pin=42),
             "Y1": cell([[L("n"), L("b")]], pin=43)},
    nodes={"n": cell([[L("s0"), L("s1")]])})
d2 = copy.deepcopy(d)
got = P._withdraw_free_cuts(d2)
check(got == ["n"], "withdrew", str(got))
check(len(d2["outputs"]["Y0"]["cover"]) == 1, "the duplicate was collapsed",
      f"{d2['outputs']['Y0']['cover']}")
equivalent(d, d2, "duplicate")

# --- 7. it must lower demand, and a registered reader is handled ---------------
print("registered reader, and the demand it hands back:")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("a")]], pin=42)},
    nodes={"n": cell([[L("s0"), L("s1")]]),
           "q": cell([[L("n"), L("q", "N")]], registered=True)})
d2 = copy.deepcopy(d)
before = P._mc_demand(d)
got = P._withdraw_free_cuts(d2)
check(got == ["n"], "withdrew", str(got))
check(P._mc_demand(d2) == before - 1, "demand fell by exactly one macrocell",
      f"{before} -> {P._mc_demand(d2)}")
equivalent(d, d2, "registered reader")

# --- 8. referenced by a PT4 CLOCK ENABLE, not by any cover --------------------
# This is the case that shipped broken. `_apply_clock_enables` moves the enable
# onto PT4 and REMOVES it from the cover, so a cover-only scan sees no reader.
print("node named only by a register's clock-enable term:")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("a")]], pin=42)},
    nodes={"n": cell([[L("s0"), L("s1")]]),
           "q": cell([[L("d")]], registered=True)})
d["nodes"]["q"]["registered"]["ce"] = {"term": [L("n"), L("e")]}
d2 = copy.deepcopy(d)
got = P._withdraw_free_cuts(d2)
check(got == ["n"], "withdrew", str(got))
no_dangling(d2, {"n"}, "clock-enable")
check(d2["nodes"]["q"]["registered"]["ce"]["term"]
      == sorted([L("s0"), L("s1"), L("e")]),
      "the cube was substituted INTO the enable term, still one product term",
      str(d2["nodes"]["q"]["registered"]["ce"]["term"]))

# --- 9. referenced by a PT5 OUTPUT ENABLE -------------------------------------
print("node named only by a PT5 output-enable term:")
d = design_of(
    outputs={"Y0": dict(cell([[L("a")]], pin=42), oe=[L("n"), L("e")]),
             "Y1": cell([[L("n"), L("b")]], pin=43)},
    nodes={"n": cell([[L("s0"), L("s1")]])})
d2 = copy.deepcopy(d)
got = P._withdraw_free_cuts(d2)
check(got == ["n"], "withdrew", str(got))
no_dangling(d2, {"n"}, "output-enable")
check(len(d2["outputs"]["Y0"]["oe"]) == 3, "the OE is still ONE product term",
      str(d2["outputs"]["Y0"]["oe"]))

# --- 10. referenced as an async SET source (a bare signal, not a cube) ---------
print("node used as an async-set source (must refuse — it is not a cube slot):")
d = design_of(
    outputs={"Y0": cell([[L("a")]], pin=42)},
    nodes={"n": cell([[L("s0"), L("s1")]]),
           "q": cell([[L("n"), L("d")]], registered=True)})
d["nodes"]["q"]["registered"]["async_set"] = {"sig": "n", "active_low": False}
d2 = copy.deepcopy(d)
check(P._withdraw_free_cuts(d2) == [], "refused")
check("n" in P._cell_specs(d2), "the cell survives")

# --- 11. an INVERTING node (must refuse) --------------------------------------
# The case that makes a naive version of this pass produce a WRONG design.
# A cell's value is the COMPLEMENT of its cover when `invert` is set, so
# substituting the cover for a positive literal is off by a complement. It is
# also not fixable by substituting the complement: ~(a&b) is an OR, it
# distributes, and the withdrawal stops being free. `tests/spichip` has exactly
# this shape: one term, two literals, thirty positive readers.
print("an inverting node (must refuse):")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("a")]], pin=42),
             "Y1": cell([[L("n"), L("b")]], pin=43)},
    nodes={"n": dict(cell([[L("s0"), L("s1")]]), invert=True)})
d2 = copy.deepcopy(d)
check(P._withdraw_free_cuts(d2) == [], "refused")
check("n" in P._cell_specs(d2), "the cell survives")

print("a toggle-encoded node (must refuse — its cover is S in D = S xor Q):")
d = design_of(
    outputs={"Y0": cell([[L("n"), L("a")]], pin=42)},
    nodes={"n": dict(cell([[L("s0"), L("s1")]]), toggle=True)})
d2 = copy.deepcopy(d)
check(P._withdraw_free_cuts(d2) == [], "refused")

print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
