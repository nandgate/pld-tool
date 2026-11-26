#!/usr/bin/env python3
"""Gate: breakout_test fits and functions.

It fits only because the packer re-encodes the counter next-state as XOR
self-toggles (`D = Q ⊕ S`, `xor_b_mux=ff_qn`). Flatten-everything needs 93
macrocells (> 60 placeable); the toggle re-encoding brings it to 51 with zero
cascade.

What is checked:
  * **fit** — pack + place_and_route + assemble succeed in ≤60 macrocells (28 tri-
    state outputs + 23 buried counter registers, no cascade expanders);
  * **re-encoding is equivalence-preserving** — for every toggle register,
    `(S ⊕ Q)` equals the ORIGINAL flattened next-state `D` (checked exhaustively on
    small cones, sampled on wide ones): the algebra is right independently of any
    fabric assumption;
  * **the dwell counter runs** — clocked, the 18-bit counter counts 1,2,3,… through
    the assembled fuses (verify.simulate);
  * **the index wrap is right** — evaluating `D = sum ⊕ Q` for each index bit with
    dwell all-ones (a wrap tick) advances index k → (k+1) mod 28, including the
    27 → 0 wrap that made those bits non-trivial.

Run: ``python3 test/test_breakout_fit.py``.
"""

import random
import sys
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import assemble                                            # noqa: E402
import pack                                                # noqa: E402
import solver                                              # noqa: E402
import verify                                              # noqa: E402
from model import Device, extract_field                    # noqa: E402

BASE = "designs/breakout_test/breakout_test"


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def eval_cover_bits(terms, values):
    """OR-of-products over ``values`` (source→bit); a 'VCC' term is constant 1."""
    return verify.eval_cover(terms, False, values)


def main():
    dev = Device("ATF1504AS")
    ok = True
    design = pack.pack(f"{BASE}.sop.json", f"{BASE}.pins")

    print("A. it packs to XOR self-toggles and FITS in <=60 macrocells")
    allc = {**design["outputs"], **design["nodes"]}
    regs = [n for n, s in allc.items() if s.get("registered")]
    tog = [n for n in regs if allc[n].get("toggle")]
    ok &= check(len(tog) >= 22, f"{len(tog)}/{len(regs)} registers are XOR self-toggles")
    ok &= check(all(len(s["cover"]) <= 5 for s in allc.values()),
                "no cone exceeds one macrocell (zero cascade expanders)")
    logic = solver.place_and_route(dev, design)             # raises if it can't fit
    placed = len(logic["outputs"]) + len(logic["nodes"])
    ok &= check(placed == 51, f"placed {placed} macrocells (28 outputs + 23 registers)")
    fuses = assemble.assemble_logic(dev, logic)

    mc = {n: logic["nodes"][n]["mc"] for n in logic["nodes"]}
    mc.update({n: logic["outputs"][n]["mc"] for n in logic["outputs"]})

    print("B. every toggle macrocell is written with the ff_qn XOR")
    def xb(m):
        f = dev._d["macrocells"][m]["xor_b_mux"]
        return dev.value_name(f, extract_field(fuses, f))
    ok &= check(all(xb(mc[n]) == "ff_qn" for n in tog),
                "all toggle registers have xor_b_mux=ff_qn")

    print("C. the re-encoding preserves logic: (S ⊕ Q) == the original D")
    _, mod = pack.load_netlist(f"{BASE}.sop.json")
    nm = pack._net_names(mod)
    drv = pack._drivers(mod)
    boundary = {b for p in mod["ports"].values() for b in p["bits"]
                if isinstance(b, int)}
    flat = pack._Flattener(nm, drv, boundary)
    net_of = {}
    for net, name in nm.items():
        net_of.setdefault(name, net)
    good = True
    rng = random.Random(1)
    for n in tog:
        dff = drv.get(net_of[n])
        q = nm.get(dff["connections"]["Q"][0])
        d_orig = pack._as_cover(flat.rail(dff["connections"]["D"][0], True, f"chk {n}"),
                                f"chk {n}") if True else None
        s_cover = allc[n]["cover"]
        support = sorted({q} | {sig for c in (d_orig, s_cover)
                               for t in c for sig, _ in t})
        combos = (product((0, 1), repeat=len(support)) if len(support) <= 14
                  else [tuple(rng.randint(0, 1) for _ in support) for _ in range(4000)])
        for combo in combos:
            v = dict(zip(support, combo))
            d_val = verify.eval_cover(d_orig, False, v)
            s_val = verify.eval_cover(s_cover, False, v) if s_cover != [[]] else 1
            if (s_val ^ v[q]) != d_val:
                good = check(False, f"{n}: (S^Q)!=D at {combo}")
                break
    ok &= check(good, "S ⊕ Q == D for all 22 toggle registers")

    print("D. clocked, the dwell counter counts up through the assembled fuses")
    dwell = [mc[f"dwell[{i}]"] for i in range(18)]
    index = [mc[f"index[{i}]"] for i in range(5)]
    tr = verify.simulate(dev, fuses, {}, cycles=10, watch=dwell)
    seq = [sum(s[dwell[i]] << i for i in range(18)) for s in tr]
    ok &= check(seq == list(range(1, 11)), f"dwell counts 1..10 (got {seq})")

    print("D. the index wrap is correct: at a dwell wrap, index k → (k+1) mod 28")
    dwell_fb = {m + "_FB": 1 for m in dwell}                # all dwell = 1 (a wrap)
    idx_terms = [verify.cascade_cover(dev, fuses, index[j]) for j in range(5)]
    fb = [index[j] + "_FB" for j in range(5)]
    good = True
    for k in range(28):
        vals = dict(dwell_fb)
        for j in range(5):
            vals[fb[j]] = (k >> j) & 1
        nxt = 0
        for j in range(5):
            q = (k >> j) & 1
            s = eval_cover_bits(idx_terms[j], vals)         # sum = S
            nxt |= (s ^ q) << j                             # D = S ⊕ Q
        want = (k + 1) % 28
        if nxt != want:
            good = check(False, f"index {k} -> {nxt}, want {want}")
            break
    ok &= check(good, "index advances 0→1→…→27→0 (all 28 states, incl. the wrap)")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
