#!/usr/bin/env python3
"""Gate (buses): multi-bit ports iterate to one macrocell per bit.

A bus adds no new *fuse* behaviour — each bit is an ordinary combinational
output — so what needs proving is the **packer plumbing**: a width-N port becomes
N independent inputs/outputs, each bit's logic cone is its own, and each bit's
pin comes from the matching `.pins` row. This test builds a synthetic `$sop`
netlist (the exact shape yosys emits — see `gate2.sop.json`) and drives it end
to end: pack -> place+route -> assemble -> decode, plus a direct check that the
two `.pins` bus-naming conventions agree, and that a one-bit port may be named
`b` or `b[0]`.

Design:  a[1:0], b inputs;  y[1:0] outputs,  y[i] = a[i] & b.
Run: ``python3 test/test_bus.py``.
"""

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device                                  # noqa: E402
from pack import pack, PackError                           # noqa: E402
from solver import place_and_route                         # noqa: E402
from assemble import assemble_logic                        # noqa: E402
from verify import truth_table                             # noqa: E402


# Nets: a[0]=2 a[1]=3 b=4  y[0]=5 y[1]=6.  TABLE "1010" == 2-input AND, both
# true-polarity (identical to gate2's a&b), one per output bit.
AND2 = {"type": "$sop",
        "parameters": {"WIDTH": format(2, "032b"), "DEPTH": format(1, "032b"),
                       "TABLE": "1010"},
        "port_directions": {"A": "input", "Y": "output"}}


def netlist():
    return {"modules": {"bus2": {
        "attributes": {"top": 1},
        "ports": {"a": {"direction": "input", "bits": [2, 3]},
                  "b": {"direction": "input", "bits": [4]},
                  "y": {"direction": "output", "bits": [5, 6]}},
        "cells": {
            "and0": {**AND2, "connections": {"A": [2, 4], "Y": [5]}},   # a[0]&b
            "and1": {**AND2, "connections": {"A": [3, 4], "Y": [6]}}},  # a[1]&b
    }}}


PINS_BRACKET = "a[0] 2 in\na[1] 3 in\nb 5 in\ny[0] 44 out\ny[1] 43 out\n"
PINS_FLAT    = "a_0 2 in\na_1 3 in\nb 5 in\ny_0 44 out\ny_1 43 out\n"
PINS_B0      = PINS_BRACKET.replace("b 5 in", "b[0] 5 in")
PINS_B1      = PINS_BRACKET.replace("b 5 in", "b[1] 5 in")   # no such bit


def with_files(nl_dict, pins_text, fn):
    with tempfile.TemporaryDirectory() as td:
        nl = Path(td) / "bus2.sop.json"
        pn = Path(td) / "bus2.pins"
        nl.write_text(json.dumps(nl_dict))
        pn.write_text(pins_text)
        return fn(str(nl), str(pn))


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. a width-N port packs to N independent inputs/outputs")
    d = with_files(netlist(), PINS_BRACKET, pack)
    ok &= check(set(d["inputs"]) == {"a[0]", "a[1]", "b"},
                f"inputs are the flattened bits: {sorted(d['inputs'])}")
    ok &= check(set(d["outputs"]) == {"y[0]", "y[1]"},
                f"outputs are the flattened bits: {sorted(d['outputs'])}")

    print("B. each bit keeps its own cone and its own .pins pin")
    ok &= check(d["outputs"]["y[0]"]["cover"] == [[("a[0]", "P"), ("b", "P")]]
                and d["outputs"]["y[0]"]["pin"] == 44,
                "y[0] = a[0] & b on pin 44")
    ok &= check(d["outputs"]["y[1]"]["cover"] == [[("a[1]", "P"), ("b", "P")]]
                and d["outputs"]["y[1]"]["pin"] == 43,
                "y[1] = a[1] & b on pin 43")

    print("C. bracket (y[i]) and flat-underscore (y_i) .pins agree")
    d_flat = with_files(netlist(), PINS_FLAT, pack)
    ok &= check(d_flat == d, "y[i] and y_i address the same RTL bits identically")

    print("E. a one-bit port is `b` or `b[0]`; any other bit is refused")
    ok &= check(with_files(netlist(), PINS_B0, pack) == d,
                "b[0] addresses the one-bit port b exactly as b does")
    try:
        with_files(netlist(), PINS_B1, pack)
        ok &= check(False, "b[1] for a one-bit port was accepted")
    except PackError as e:
        ok &= check("b" in str(e), f"b[1] is refused: {str(e)[:70]}")

    print("D. end to end: place+route -> assemble -> decode is functionally right")
    placement = place_and_route(dev, d)
    fuses = assemble_logic(dev, placement)
    mc_of = {out: placement["outputs"][out]["mc"] for out in d["outputs"]}
    # Confirm each bit decodes to a&b of its OWN a-bit — i.e. the two bits did
    # not get cross-wired.  a[0]=pin2=M5, a[1]=pin3=M4, b=pin5=M3.
    pad_of = {"a[0]": "M5_PAD", "a[1]": "M4_PAD", "b": "M3_PAD"}
    for out, abit in (("y[0]", "a[0]"), ("y[1]", "a[1]")):
        tt = truth_table(dev, fuses, mc_of[out], [pad_of[abit], pad_of["b"]])
        good = all(tt[(x, y)] == (x & y) for x in (0, 1) for y in (0, 1))
        ok &= check(good, f"{out} == {abit} & b over all 4 rows (not cross-wired)")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
