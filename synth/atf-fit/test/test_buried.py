#!/usr/bin/env python3
"""Gate (buried nodes): pinless registers whose feedback drives the array.

Three designs, same buried-register structure (`reg q<=a; y=q&b; z=q|b`, `q` on
no package pin — its `MC<n>_FB` feedback is the only way out):

  * `buriedff` — y, z pinned in the **same** block; q's feedback routes into that
    one block;
  * `xblock`   — y in block A, z in block D, so q's feedback must route into
    **two** blocks, exercising the globally-connected UIM cross-block;
  * `buriedar` — a buried register with an **async reset** (-> global GCLR) read
    by one output, exercising the buried-node + reset recipes together.

For each, q forced onto MC15 and left free, the bitstream is stepped with
`verify.simulate` against the RTL clocked the same way (`rtl_oracle.sim_design`,
clear released). Free placement lands q on a buried MC and routes its feedback
into every consumer's block.

The simulator is our own model, so these are regression checks; a buried
register is proven on the part. Needs z3 and iverilog.
Run: ``python3 test/test_buried.py``.
"""

import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device, extract_field                  # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from rtl_oracle import sim_design                          # noqa: E402


def steps(n=64, seed=34):
    rng = random.Random(seed)
    return [{"a": rng.randint(0, 1), "b": rng.randint(0, 1)} for _ in range(n)]


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def block_of(dev, mc):
    return dev._d["macrocells"][mc]["block"]


def fb_blocks(dev, fuses, mc):
    """Blocks whose UIM routes ``mc``'s feedback ``MC<n>_FB``."""
    src = mc + "_FB"
    return {b for b in "ABCD" for sw in dev._d["blocks"][b]["switches"]
            if dev.value_name(dev._d["switches"][sw]["mux"],
                              extract_field(fuses, dev._d["switches"][sw]["mux"])) == src}


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. pack models q as a buried register feeding y and z (buriedff)")
    d = pack("designs/buriedff/buriedff.sop.json", "designs/buriedff/buriedff.pins")
    q = d["nodes"].get("q")
    ok &= check(q is not None and q["registered"] == {"clock_pin": 37}
                and q["cover"] == [[("a", "P")]], f"node q = DFF(a) on clk 37 ({q})")
    ok &= check("q" not in d["inputs"] and "q" not in d["outputs"],
                "q is a node, not a pin (input/output)")

    print("B. q forced onto MC15 and left free -> follows the RTL (all designs)")
    for name in ("buriedff", "xblock", "buriedar"):
        for forced in ("MC15", None):
            design = pack(f"designs/{name}/{name}.sop.json", f"designs/{name}/{name}.pins")
            if forced:
                design["nodes"]["q"]["mc"] = forced
            lp = place_and_route(dev, design)
            bad, want = sim_design(dev, assemble_logic(dev, lp), ROOT / "designs" / name,
                                   steps())
            ok &= check(not bad, f"{name}: q on {lp['nodes']['q']['mc']}, "
                                 f"{len(want) - len(bad)}/{len(want)} edges")

    print("B2. buriedar: the buried register carries the async clear to GCLR")
    design = pack("designs/buriedar/buriedar.sop.json", "designs/buriedar/buriedar.pins")
    lp = place_and_route(dev, design)
    qmc = lp["nodes"]["q"]["mc"]
    fuses = assemble_logic(dev, lp)
    gclr = dev._d["macrocells"][qmc]["gclr_mux"]
    ginv = dev._d["globals"]["GCLR"]["invert"]
    ok &= check(dev.value_name(gclr, extract_field(fuses, gclr)) == "GCLR"
                and dev.value_name(ginv, extract_field(fuses, ginv)) == "on"
                and "rstn" not in design["inputs"],
                f"q ({qmc}) gclr_mux=GCLR, GCLR.invert=on, rstn not an array input")

    print("C. integration: free placement uses a buried MC + routes feedback")
    for name, want_blocks in (("buriedff", 1), ("xblock", 2)):
        design = pack(f"designs/{name}/{name}.sop.json", f"designs/{name}/{name}.pins")
        lp = place_and_route(dev, design)
        qmc = lp["nodes"]["q"]["mc"]
        fuses = assemble_logic(dev, lp)
        # "Buried" means the macrocell drives no package pin. That is true of the
        # 32 unbonded cells, and equally of a JTAG-pad cell whose output driver is
        # forced off (`oe_mux=GND`) — which is where the solver may now legally
        # place a node.
        pad = dev._d["macrocells"][qmc].get("pad")
        oe = dev._d["macrocells"][qmc]["oe_mux"]
        driver_off = extract_field(fuses, oe) == oe["values"]["GND"]
        buried = pad not in dev._d["pins"]["TQFP44"] or driver_off
        consumer_blocks = {block_of(dev, o["mc"]) for o in lp["outputs"].values()}
        routed = fb_blocks(dev, fuses, qmc)
        ok &= check(buried and routed == consumer_blocks and len(routed) == want_blocks,
                    f"{name}: q on buried {qmc}; {qmc}_FB routed into "
                    f"{sorted(routed)} == consumers {sorted(consumer_blocks)}")

    print("D. a buried register behind a SPARE bonded pin does not drive it")
    # MC1's pad is TQFP 6, which buriedff does not declare. The buried config's
    # `oe_mux=VCC_pt5` would drive that pin; `assemble` turns it off. The
    # register still works through its feedback.
    design = pack("designs/buriedff/buriedff.sop.json", "designs/buriedff/buriedff.pins")
    design["nodes"]["q"]["mc"] = "MC1"
    lp = place_and_route(dev, design)
    fuses = assemble_logic(dev, lp)
    oe = dev._d["macrocells"]["MC1"]["oe_mux"]
    ok &= check(dev.value_name(oe, extract_field(fuses, oe)) == "GND",
                "q on MC1 (TQFP 6, spare): oe_mux=GND")
    driven = sorted(int(dev.pinmap[r["pad"]]) for m, r in dev._d["macrocells"].items()
                    if r.get("pad") in dev.pinmap
                    and dev.value_name(r["oe_mux"], extract_field(fuses, r["oe_mux"])) != "GND")
    ok &= check(driven == [43, 44], f"the only driven pins are y and z ({driven})")
    bad, want = sim_design(dev, fuses, ROOT / "designs" / "buriedff", steps())
    ok &= check(not bad, f"and q still works: {len(want) - len(bad)}/{len(want)} edges")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
