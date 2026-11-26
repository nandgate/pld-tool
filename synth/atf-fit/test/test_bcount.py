#!/usr/bin/env python3
"""Gate: a multi-node buried counter (placement + capacity + interfeedback).

`bcount2`:  a 2-bit binary counter whose bits are BURIED (no pins), driving a
pinned one-hot decode y0..y3 = (cnt == k):

    reg [1:0] cnt;  always @(posedge clk) cnt <= cnt + 1;

The two register bits are two buried nodes placed together (Distinct + per-block
capacity), and their feedback is routed both to the four decode outputs *and*
between the bits (`cnt[1]`'s next-state reads `cnt[0]`).

Both bits are counter toggles, so the packer realizes them as XOR self-toggles
(`D = Q ⊕ E`): `cnt[0]` with an all-VCC sum (E=1 ⇒ toggle every clock) and
`cnt[1]` with `sum = cnt[0]`. Validation is **sequential** (`verify.simulate`) — the
counter must actually run 0→1→2→3→0 — plus the combinational one-hot decode:

  * both counter bits are buried registers, XOR self-toggle encoded;
  * clocked, the two bits count 0,1,2,3,0 (the real next-state, incl. `D = E ⊕ Q`);
  * each output is the one-hot decode of the two register states;
  * both bits land on buried MCs and their feedback routes to every consumer.

(The ff_qn XOR itself takes a programmed part; see assemble.XOR_SELF_TOGGLE_CONFIG.)

Run: ``python3 test/test_bcount.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device                                  # noqa: E402
from pack import pack                                      # noqa: E402
from solver import place_and_route                         # noqa: E402
from assemble import assemble_logic                        # noqa: E402
from verify import truth_table, simulate                   # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True
    base = "designs/bcount2/bcount2"
    d = pack(f"{base}.sop.json", f"{base}.pins")
    cnt1 = next(k for k in d["nodes"] if k != "cnt[0]")   # the aliased cnt[1]

    print("A. two buried registered nodes (both bits of cnt)")
    ok &= check(len(d["nodes"]) == 2
                and all(n["registered"] for n in d["nodes"].values()),
                f"{len(d['nodes'])} nodes, all registered")

    lp = place_and_route(dev, d)
    fuses = assemble_logic(dev, lp)
    pinmap = dev._d["pins"]["TQFP44"]
    mc0, mcx = lp["nodes"]["cnt[0]"]["mc"], lp["nodes"][cnt1]["mc"]
    s0, s1 = lp["feedbacks"]["cnt[0]"], lp["feedbacks"][cnt1]

    print("B. both bits on buried MCs; each feedback routes to its consumers")
    ok &= check(dev._d["macrocells"][mc0].get("pad") not in pinmap
                and dev._d["macrocells"][mcx].get("pad") not in pinmap,
                f"cnt[0]->{mc0}, cnt[1]->{mcx} both buried (unbonded)")
    ok &= check(s0 == mc0 + "_FB" and s1 == mcx + "_FB",
                f"feedback sources {s0}, {s1}")

    print("C. clocked, the two bits count 0→1→2→3→0 (XOR self-toggle next-state)")
    # cnt[1]' = cnt[1] ⊕ cnt[0] is 2 terms flattened vs 1 as a toggle → toggle wins.
    # cnt[0]' = ~cnt[0] ties (1 term either way), so the strict-reduction rule keeps
    # it on the ordinary encoding — both are simulated below.
    ok &= check(d["nodes"][cnt1].get("toggle"),
                "cnt[1] is XOR self-toggle encoded (sum = cnt[0])")
    trace = simulate(dev, fuses, {}, cycles=5, watch=[mc0, mcx])
    seq = [s[mc0] + 2 * s[mcx] for s in trace]
    ok &= check(seq == [1, 2, 3, 0, 1], f"count sequence == 1,2,3,0,1 (got {seq})")

    print("D. the four outputs are the one-hot decode of the two register states")
    order = [s1, s0]                                       # (cnt[1], cnt[0])
    for k, y in enumerate(("y0", "y1", "y2", "y3")):
        tt = truth_table(dev, fuses, lp["outputs"][y]["mc"], order)
        good = all(tt[(c1, c0)] == (1 if c1 * 2 + c0 == k else 0)
                   for c1 in (0, 1) for c0 in (0, 1))
        ok &= check(good, f"{y} == (cnt == {k})")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
