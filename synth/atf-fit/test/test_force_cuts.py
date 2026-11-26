#!/usr/bin/env python3
"""Gate: `ATF_FIT_CUTS` replays a cut set faithfully.

`ATF_FIT_CUTS` replaces the cut SEARCH and nothing else, so a cut set can be
studied apart from whatever proposed it.

**An injector that perturbs anything makes every result taken with it void.**
So the first assertion here is the calibration, not the capability: forcing the
set `pack()` already chooses must reproduce the SAME design.

A calibration that only ever compares things that are equal is blind, so the
second assertion is the CONTROL: forcing a set that differs must produce a
design that differs.

Run: ``python3 test/test_force_cuts.py``  (no container, no z3)
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import pack as P                                          # noqa: E402

ok = True


def check(cond, what):
    global ok
    print("  %-58s %s" % (what, "ok" if cond else "FAIL"))
    ok = ok and bool(cond)


# Each arm runs in its own interpreter: ATF_FIT_CUTS is read at module scope, so
# an in-process test would be measuring one import's view of the environment.
RUNNER = r"""
import hashlib, json, sys
sys.path.insert(0, %r)
import pack
d = pack.pack(sys.argv[1], sys.argv[2])
print("DIGEST", hashlib.sha256(
    json.dumps(d, sort_keys=True, default=str).encode()).hexdigest())
print("CELLS", len(d["outputs"]) + len(d.get("nodes", {})))
""" % str(ROOT)


def run(sop, pins, cuts=None):
    """Pack in a subprocess; return (digest, cell count, chosen cut set)."""
    env = dict(os.environ, PYTHONHASHSEED="0", ATF_FIT_DUMP_CUTS="1")
    if cuts is not None:
        env["ATF_FIT_CUTS"] = cuts
    p = subprocess.run([sys.executable, "-c", RUNNER, str(sop), str(pins)],
                       capture_output=True, text=True, env=env)
    if p.returncode:
        return None, None, p.stderr.strip().splitlines()[-1]
    out = dict(line.split(None, 1) for line in p.stdout.splitlines())
    dumped = [l for l in p.stderr.splitlines() if "cut set" in l][0]
    return out["DIGEST"], int(out["CELLS"]), dumped.split("nets): ")[-1].strip()


def cuttable(sop):
    """Every net the search itself could have taken — the injector's domain."""
    _, mod = P.load_netlist(str(sop))
    nm, drv = P._net_names(mod), P._drivers(mod)
    return sorted(nm[b] for b in drv
                  if drv[b].get("type") == "$sop" and nm.get(b))


# `shared` chooses a NON-empty set, `bcount2` chooses an empty one: replaying a
# search result and forcing a set onto a design that wanted none are different
# paths through pack(), and both have to hold.
for name in ("shared", "bcount2"):
    d = ROOT / "designs" / name
    sop, pins = d / ("%s.sop.json" % name), d / ("%s.pins" % name)
    print("%s:" % name)

    base, cells, chosen = run(sop, pins)
    check(base is not None, "packs (chosen cut set: %s)" % (chosen or "<empty>"))

    # CALIBRATION — replaying the chosen set must change nothing at all.
    replay, replay_cells, _ = run(sop, pins, cuts=chosen)
    check(replay == base, "forcing the chosen set reproduces the design")
    check(replay_cells == cells, "and the same macrocell count (%s)" % cells)

    # CONTROL — the calibration above only ever compares things that should be
    # equal, which is exactly how a blind check looks. So: forcing a set that
    # DIFFERS must produce a design that differs.
    #
    # It asserts only that, and deliberately. The obvious stronger claim —
    # "an added cut costs exactly one macrocell" — is FALSE: `shared` goes
    # 5 -> 5. A cut set is an input to
    # MAPPING, and the factoring passes run afterwards, so the final node set is
    # not the cut set (forcing both of `shared`'s cuttable nets yields a design
    # with ONE node, and a different one). Not investigated further -- the
    # injector's job is faithful replay, which the calibration establishes.
    extra = [c for c in cuttable(sop)
             if c not in set(filter(None, chosen.split(",")))][:1]
    check(bool(extra), "the design has an alternative net to force")
    if extra:
        forced = ",".join(sorted(set(filter(None, chosen.split(","))) | set(extra)))
        other, other_cells, _ = run(sop, pins, cuts=forced)
        check(other is not None and other != base,
              "forcing a DIFFERENT set changes the design")

# The injector must STEER the mapping, not merely correlate with it. On `shared`
# the free run buries `...$118`; forcing `...$121` alone must bury `...$121`
# instead. Measured, not assumed -- and it is the assertion that would fail if
# ATF_FIT_CUTS were quietly ignored while the search ran anyway.
print("the forced set actually steers the mapping:")
d = ROOT / "designs" / "shared"
sop, pins = d / "shared.sop.json", d / "shared.pins"
alt = [c for c in cuttable(sop) if c.endswith("$121")]
check(bool(alt), "the alternative net is present in this netlist")
if alt:
    NODES = r"""
import json, sys
sys.path.insert(0, %r)
import pack
d = pack.pack(sys.argv[1], sys.argv[2])
sys.stdout.write("JSON" + json.dumps(sorted(d.get("nodes", {}))) + "\n")
""" % str(ROOT)

    def nodes_of(cuts):
        env = dict(os.environ, PYTHONHASHSEED="0")
        if cuts is not None:
            env["ATF_FIT_CUTS"] = cuts
        p = subprocess.run([sys.executable, "-c", NODES, str(sop), str(pins)],
                           capture_output=True, text=True, env=env)
        line = [l for l in p.stdout.splitlines() if l.startswith("JSON")]
        return json.loads(line[0][4:]) if line else None

    check(nodes_of(alt[0]) == alt, "forcing it buries that net and not the other")

# THE MUTATION THAT THE SMALL DESIGNS ABOVE CANNOT CATCH.
#
# Making the injector skip `_withdraw_free_cuts` whenever a set is forced --
# i.e. the injector quietly changing the pipeline it claims only to feed, the one
# failure that would void every result taken with it -- leaves the gate above
# PASSING. The withdrawal fires on exactly ONE design in this tree, so no small
# case can see it.
#
# So the forced path is exercised on `tests/spichip`, where it does fire: the same forced
# cut set with the withdrawal on and off must give DIFFERENT designs. Two forced
# packs, ~12s each -- the free run is 2m19s and is not needed for this.
print("the forced path still runs the passes it claims only to feed:")
sp_net = ROOT.parent.parent / "tests" / "spichip" / "build" / "spichip.words.json"
sp_pins = ROOT.parent.parent / "tests" / "spichip" / "spichip.pins"
# A missing netlist is a FAILURE, not a skip: a gate that quietly stands down is
# the blind-gate failure this project keeps hitting.
check(sp_net.exists(), "SPIchip netlist present (else: make in tests/spichip)")
if sp_net.exists():
    SP_CUTS = ("$w$and$1$y,$w$and$121$y,$w$and$22$y,$w$and$258$y,"
               "$w$and$3$y,$w$and$7$y,$w$or$124$y,$w$or$85$y")

    def sp_run(no_wfc):
        env = dict(os.environ, PYTHONHASHSEED="0", ATF_FIT_WFC_DUAL="1",
                   ATF_FIT_CUTS=SP_CUTS, ATF_FIT_DUMP_CUTS="1")
        if no_wfc:
            env["ATF_FIT_NO_WFC"] = "1"
        p = subprocess.run([sys.executable, "-c", RUNNER, str(sp_net), str(sp_pins)],
                           capture_output=True, text=True, env=env)
        if p.returncode:
            return None, None
        out = dict(l.split(None, 1) for l in p.stdout.splitlines())
        return out["DIGEST"], int(out["CELLS"])

    on_d, on_c = sp_run(False)
    off_d, off_c = sp_run(True)
    check(on_d is not None and off_d is not None, "tests/spichip packs both ways")
    check(on_d != off_d, "withdrawal on/off give different designs under ATF_FIT_CUTS")
    check(on_c is not None and off_c is not None and on_c < off_c,
          "and it retires cells inside the forced path (%s -> %s)" % (off_c, on_c))

# A typo must fail at the injector with a name, not surface as a confusing error
# from somewhere deep in the packer -- or worse, silently pack a different set.
print("rejects bad input:")
d = ROOT / "designs" / "shared"
sop, pins = d / "shared.sop.json", d / "shared.pins"
_, mod = P.load_netlist(str(sop))
nm, drv = P._net_names(mod), P._drivers(mod)

for spec, why in ((" no_such_net ", "no such net"),
                  (sorted(nm[b] for b in drv
                          if drv[b].get("type") != "$sop" and nm.get(b))[:1],
                   "not a $sop net")):
    spec = spec if isinstance(spec, str) else (spec[0] if spec else None)
    if spec is None:
        continue
    try:
        P._resolve_cuts(spec, nm, drv)
        check(False, "%r rejected" % spec[:28])
    except P.PackError as e:
        check(why in str(e), "%r rejected: %s" % (spec.strip()[:28], why))

print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
