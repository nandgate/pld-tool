#!/usr/bin/env python3
"""Gate: a tri-state pad whose data is a constant.

`designs/opad`:  y = en ? 1'bz : 1'b0;  z = en ? 1'bz : 1'b1;  w = en ? d : 1'bz

`en ? 1'bz : 1'b0` is an open-drain pad: it drives low or lets go. The macrocell
does it with an empty cover (0), the XOR invert for 1, and the enable on PT5 as
for any tri-state pad.

  A. `pack`, both front ends: y and z are empty covers, z inverted, both enabled
     by NOT en; w keeps its data term and its enable.
  B. the BITSTREAM, walked against the RTL over every input, hi-Z rows included.
  C. an `x` as tri-state data is refused by name.

Needs z3 and iverilog. Run: ``python3 test/test_opad.py``.
"""

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device                                 # noqa: E402
from pack import pack, PackError                          # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from rtl_oracle import walk_design                         # noqa: E402

D = ROOT / "designs" / "opad"
PINS = str(D / "opad.pins")
SOP, WORDS = str(D / "opad.sop.json"), str(D / "opad.words.json")

fails = []


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    if not cond:
        fails.append(msg)
    return bool(cond)


def main():
    dev = Device("ATF1504AS")
    for label, net in (("sop ", SOP), ("word", WORDS)):
        print(f"{label}:")
        print("  A. pack")
        o = pack(net, PINS)["outputs"]
        check(o["y"]["cover"] == [] and o["y"]["invert"] is False
              and o["y"]["oe"] == [("en", "N")],
              f"y: empty cover, not inverted, enabled by ~en ({o['y']['cover']}, "
              f"{o['y']['invert']}, {o['y']['oe']})")
        check(o["z"]["cover"] == [] and o["z"]["invert"] is True
              and o["z"]["oe"] == [("en", "N")],
              f"z: empty cover, inverted, enabled by ~en ({o['z']['cover']}, "
              f"{o['z']['invert']}, {o['z']['oe']})")
        check(o["w"]["cover"] == [[("d", "P")]] and o["w"]["oe"] == [("en", "P")],
              f"w: data d, enabled by en ({o['w']['cover']}, {o['w']['oe']})")

        print("  B. the bitstream against the RTL")
        fuses = assemble_logic(dev, place_and_route(dev, pack(net, PINS)))
        bad, rows = walk_design(dev, fuses, D)
        check(rows and not bad,
              f"{len(rows) - len(bad)}/{len(rows)} rows agree "
              f"({sum('z' in e for _, e in rows)} of them with a hi-Z pin)")

    print("C. what is refused, and by name")
    d = json.loads(Path(SOP).read_text())
    for c in d["modules"]["opad"]["cells"].values():
        if c["type"] == "$_TBUF_" and c["connections"]["A"] == ["0"]:
            c["connections"]["A"] = ["x"]
    f = Path(tempfile.mkstemp(suffix=".json")[1])
    f.write_text(json.dumps(d))
    try:
        pack(str(f), PINS)
        check(False, "an 'x' as tri-state data is refused")
    except PackError as e:
        check("'x'" in str(e) and "tri-state data" in str(e),
              f"'x' data refused by name: {str(e).splitlines()[-1]}")

    print("PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
