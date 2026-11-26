#!/usr/bin/env python3
"""General two-input macrocell XOR: `pt2_mux=xor` ⇒ the cell computes `sum ⊕ PT2`.

The ATF1504AS macrocell has TWO XOR forms, not one:

  * the **self-toggle** (`xor_b_mux=ff_qn`, `D = sum ⊕ Q`) — test_xor_toggle.py;
  * a **general** XOR, where `pt2_mux=xor` takes PT2 out of the sum and feeds it
    to the XOR's second input. This file gates that one.

It takes TWO fuses. `pt2_mux=xor` on its own, with `xor_invert=on`, simply
**DROPS PT2** — the cell computes `sum` and a product term of logic disappears
with no error. `xor_invert=off` is what routes PT2 into the XOR. Authority:
`/opt/prjbureau/docs/options/logic.rst` ("PT1/PT2 routing group") and the
32-combination hardware sweep in `/opt/prjbureau/notes/xor.txt`.

A decoder with no notion of `pt2_mux` reports such a cell as an **OR** of its
two terms, and `output_function` can read the same `xor_invert=off` as "invert
the sum" -- two wrong answers, no error. Section B springs that trap on the
bitstream our own assembler writes in A, so neither wrong reading can come back.

Run: ``python3 test/test_pt2xor.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import jesd                                               # noqa: E402
import verify                                             # noqa: E402
from model import Device, extract_field, replace_field    # noqa: E402
from assemble import (_apply_xor_pt, set_pterm, set_mc_field,   # noqa: E402
                      set_switch)

ok = True


def check(cond, msg, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'OK' if cond else 'XX'}] {msg}{('  — ' + detail) if detail else ''}")


def field(dev, fuses, mc, key):
    f = dev._d["macrocells"][mc][key]
    return dev.value_name(f, extract_field(fuses, f))


def main():
    dev = Device("ATF1504AS")

    # -- A. the write side round-trips ----------------------------------------
    print("A. assemble writes it, verify reads it back")
    blank = jesd.read_jed((ROOT / "templates" / "ATF1504AS.jed").read_bytes())[0]
    w = list(blank)
    mc = "MC11"
    block = dev._d["macrocells"][mc]["block"]
    pp = dev._d["blocks"][block]["pterm_points"]
    # pterm_points maps column NAME -> crosspoint index; set_pterm takes indices.
    # Route three DISTINCT pad sources first: on the erased template every UIM
    # switch sits at GND1, so without this all three literals decode to the same
    # source and the functional check below collapses to one variable — a test
    # that passes trivially is not a test.
    uim_p = sorted((pp[c], c) for c in pp if c.startswith("UIM") and c.endswith("_P"))
    chosen = []
    used = set()
    for idx, cname in uim_p:
        sw = cname[:-2]                                    # UIM44_P -> UIM44
        pads = [s for s in dev._d["switches"][sw]["mux"]["values"]
                if s.endswith("_PAD") and s not in used]
        if not pads:
            continue
        set_switch(w, dev, sw, pads[0])
        used.add(pads[0])
        chosen.append(idx)
        if len(chosen) == 3:
            break
    assert len(chosen) == 3, "could not route three distinct pad sources"
    sum_cols = [chosen[0]]                                 # 1-literal sum on PT1
    xor_cols = chosen[1:3]                                 # 2-literal XOR on PT2
    set_mc_field(w, dev, mc, "oe_mux", "VCC_pt5")          # make it a driven cell
    set_pterm(w, dev, mc, "PT1", sum_cols)
    _apply_xor_pt(w, dev, mc, xor_cols, False)

    check(field(dev, w, mc, "pt2_mux") == "xor", "wrote pt2_mux=xor")
    check(field(dev, w, mc, "xor_invert") == "off", "wrote xor_invert=off")
    back = verify.xor_pt_term(dev, w, mc)
    check(back is not None and len(back) == 2 and len({s for s, _ in back}) == 2,
          "decoded the 2-literal XOR operand back, on DISTINCT sources", f"{back}")
    rt, rinv, rxor = verify.output_function(dev, w, mc)
    check(len(rt) == 1 and rxor is not None and rinv is False,
          "round-trip: 1 sum term + an XOR operand, no invert",
          f"terms={len(rt)} xor={len(rxor or [])} invert={rinv}")

    check(all(t == "VCC" or sorted(t) != sorted(rxor or []) for t in rt),
          "the XOR operand does not ALSO appear as a cover term")

    # functional: out = sum ⊕ pt2, checked over all 8 assignments
    srcs = sorted({s for t in list(rt) + [rxor] for s, _ in t})
    bad = []
    for bits in range(1 << len(srcs)):
        vals = {s: (bits >> i) & 1 for i, s in enumerate(srcs)}
        got = verify.eval_cover(rt, rinv, vals, rxor)
        want = verify.eval_cover(rt, False, vals) ^ verify.eval_cover([rxor], False, vals)
        if got != want:
            bad.append((vals, got, want))
    check(not bad and len(srcs) == 3,
          "eval_cover computes sum ⊕ PT2 over all 8 assignments of 3 real sources",
          f"{len(srcs)} sources, {len(bad)} mismatches")


    # -- B. the silent-loss case ----------------------------------------------
    print("\nB. pt2_mux=xor WITHOUT xor_invert=off drops PT2 (the trap)")
    trap = list(w)
    xf = dev._d["macrocells"][mc]["xor_invert"]
    replace_field(trap, xf, xf["values"]["on"])
    check(verify.xor_pt_term(dev, trap, mc) is None,
          "xor_pt_term() reports NO xor — PT2 is dropped, not XOR'd")
    t2, inv2, xt2 = verify.output_function(dev, trap, mc)
    check(xt2 is None and len(t2) == 1,
          "the cell degenerates to its 1-term sum", f"terms={t2} xor={xt2}")

    # -- D. the guard ----------------------------------------------------------
    print("\nD. xor_pt + invert is refused (they are the same fuse)")
    try:
        _apply_xor_pt(list(blank), dev, mc, xor_cols, True)
        check(False, "_apply_xor_pt raises when invert is also requested")
    except AssertionError:
        check(True, "_apply_xor_pt raises when invert is also requested")

    print("\n" + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
