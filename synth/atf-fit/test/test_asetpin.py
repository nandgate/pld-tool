#!/usr/bin/env python3
"""A PINNED async-set register keeps its pad.

`asetpin`:  always @(posedge clk or negedge rstn) s <= !rstn ? 1 : a;  assign o = s;

`o` is directly the ``$_DFF_PP1_`` register on a pad. ``oe_mux=VCC_pt5`` is a
single encoding with two readings, fixed by ``pt5_func``: it selects PT5 when
that is ``oe``, and plain VCC when it is ``as``. So the macrocell holds the
register, spends PT5 on the set term, and still drives a permanently-enabled
pad. `tests/spichip`'s ``O[0..3]`` are built this way.

Test B checks the fields we write, test C that the register still behaves, by
simulation. Test D pins down the case that *is* a real conflict -- a
**tri-state** async-set output, where the enable and the set both want PT5 --
and confirms that one is still split.

Run: ``python3 test/test_asetpin.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device, extract_field                   # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from verify import simulate, _async_set_term              # noqa: E402

# What "async-set register, still driving its pad" looks like in fuse fields.
ASET_ON_PAD = {"storage": "dff", "pt5_func": "as", "pt5_mux": "as_oe",
               "oe_mux": "VCC_pt5", "o_mux": "sync"}


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def fields(dev, fuses, mc, keys):
    out = {}
    for key in keys:
        field = dev._d["macrocells"][mc][key]
        val = extract_field(fuses, field)
        out[key] = next((k for k, v in field["values"].items() if v == val), val)
    return out


def main():
    dev = Device("ATF1504AS")
    d = ROOT / "designs" / "asetpin"
    ok = True

    print("B. we keep the register on its pad")
    design = pack(str(d / "asetpin.sop.json"), str(d / "asetpin.pins"))
    o = design["outputs"]["o"]
    ok &= check((o.get("registered") or {}).get("async_set", {}).get("sig")
                == "rstn",
                f"o is itself the async-set register ({o.get('registered')})")
    ok &= check("o$areg" not in design.get("nodes", {}),
                "no buried duplicate was split out")

    placement = place_and_route(dev, design)
    pads = placement["inputs"]
    fuses = assemble_logic(dev, placement)
    mc = placement["outputs"]["o"]["mc"]
    got = fields(dev, fuses, mc, ASET_ON_PAD)
    ok &= check(got == ASET_ON_PAD, f"{mc} (o's pad): {got}")

    print("C. and it still behaves like an async-set flop")
    ok &= check(_async_set_term(dev, fuses, mc) is not None,
                f"{mc} carries an async-set product term on PT5")

    def q_after(rstn, a):
        inp = {pads["rstn"]: rstn, pads["a"]: a}
        return simulate(dev, fuses, inp, 3, [mc])[-1][mc]

    ok &= check(q_after(rstn=0, a=0) == 1, "rstn=0 (set): Q = 1")
    ok &= check(q_after(rstn=1, a=0) == 0, "rstn=1, a=0: Q loads 0")
    ok &= check(q_after(rstn=1, a=1) == 1, "rstn=1, a=1: Q loads 1")

    print("D. a TRI-STATE async-set output is a real PT5 conflict, and is split")
    t = ROOT / "designs" / "asettri"
    tri = pack(str(t / "asettri.sop.json"), str(t / "asettri.pins"))
    to = tri["outputs"]["o"]
    ok &= check(to["registered"] is None and to["cover"] == [[("o$areg", "P")]],
                f"o became a pass-through of the buried register ({to['cover']})")
    ok &= check(to["oe"] is not None, "…and its pad keeps PT5 for the enable")
    node = tri.get("nodes", {}).get("o$areg", {})
    ok &= check((node.get("registered") or {}).get("async_set", {}).get("sig")
                == "rstn", f"o$areg is the buried async-set register")

    tplace = place_and_route(dev, tri)
    tfuses = assemble_logic(dev, tplace)
    pad_mc, reg_mc = tplace["outputs"]["o"]["mc"], tplace["nodes"]["o$areg"]["mc"]
    ok &= check(pad_mc != reg_mc, f"they are different macrocells "
                                  f"({pad_mc} pad, {reg_mc} register)")
    ok &= check(_async_set_term(dev, tfuses, reg_mc) is not None
                and _async_set_term(dev, tfuses, pad_mc) is None,
                "the set term is on the buried cell's PT5, not the pad's")
    ok &= check(fields(dev, tfuses, pad_mc, ["pt5_func"])["pt5_func"] == "oe",
                f"{pad_mc} spends PT5 on the output enable")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
