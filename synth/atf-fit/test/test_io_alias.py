#!/usr/bin/env python3
"""Gate: a declared `io` pin must not vanish.

`designs/ioalias`:  p = oe ? a : 1'bz;  y = p;   (a DIRECT pad-to-pad copy)

After `opt` both ports carry one net. Keyed by the NET name, the second port
would overwrite the first: the bitstream would put the output enable on `y`'s
pin and leave `p`'s pin with `oe_mux=GND` -- driver off, pad dead -- while
printing no warning and verifying clean. (`designs/io1` has `y = ~p`, so its
nets differ.)

Two independent things are checked here, because the fix has two halves:

  A. `_shared_net_owners` keeps BOTH pads, the `inout` one owning the enable.
  B. the refusal guard fires anyway if some future pass drops a declared pin --
     checked by disabling the owner logic, which reproduces the defect.

Run: ``python3 test/test_io_alias.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import pack as packmod                                    # noqa: E402
from model import Device, extract_field                   # noqa: E402
from pack import pack, PackError                          # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402

D = ROOT / "designs" / "ioalias"
NET, PINS = str(D / "ioalias.sop.json"), str(D / "ioalias.pins")


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return bool(cond)


def oe_of(dev, fuses, pin):
    pad = next(p for p, n in dev.pinmap.items() if int(n) == pin)
    mc = next(m for m, r in dev._d["macrocells"].items() if r.get("pad") == pad)
    f = dev._d["macrocells"][mc]["oe_mux"]
    v = extract_field(fuses, f)
    return next(k for k, val in f["values"].items() if val == v)


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. both declared pins survive the fit")
    design = pack(NET, PINS)
    by_pin = {s["pin"]: (n, s) for n, s in design["outputs"].items()}
    ok &= check(44 in by_pin, "the `io` pin 44 is placed")
    ok &= check(43 in by_pin, "the `out` pin 43 is placed")
    if 44 in by_pin and 43 in by_pin:
        ok &= check(by_pin[44][1]["oe"] is not None,
                    "the output enable is on the `io` pin, not the copy")
        ok &= check(by_pin[43][1]["oe"] is None, "the copy is always driven")
        src = {s for term in by_pin[43][1]["cover"] for s, _ in term}
        ok &= check(src == {by_pin[44][0]},
                    f"the copy reads the io pad back ({src})")

    print("B. the bitstream drives both pads")
    fuses = assemble_logic(dev, place_and_route(dev, design))
    ok &= check(oe_of(dev, fuses, 44) != "GND", "pin 44's driver is enabled")
    ok &= check(oe_of(dev, fuses, 43) != "GND", "pin 43's driver is enabled")

    print("C. a dropped pin is REFUSED, not emitted")
    saved = packmod._shared_net_owners
    packmod._shared_net_owners = lambda mod: {}          # the old behaviour
    try:
        pack(NET, PINS)
        ok &= check(False, "PackError raised for the unplaced pin")
    except PackError as e:
        ok &= check("44" in str(e), f"PackError names the pin: {e}")
    finally:
        packmod._shared_net_owners = saved

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
