#!/usr/bin/env python3
"""Gate for `fixture_bench.py` -- the tool that puts fixture designs on the part.

No hardware: this checks what `prepare` builds and what `run` concludes from
minipro's output. Every refusal is exercised on a case built to trigger it, and
the thing each check protects is broken on purpose:

  A. the clock moves off a reserved pin, and only a clock; a signal on a
     reserved pin, a clock with nowhere to go, and a `board` line are refused;
  B. a stateful trace: option B's power-up cells are counted, the loop closes;
  C. a trace that does NOT return to its start state is refused;
  D. an `x` after the first gate-high row is refused, not assumed;
  E. `--mutate` counts the rows it changes; a missing or no-op mutation is
     refused;
  F. a bitstream driving an undeclared pin is caught;
  G. minipro's verdict parses, and output with no verdict is not a pass;
  H. `io` and two-clock designs are refused by name.

Needs z3, iverilog and pb (the container). Run: ``python3 test/test_fixture_bench.py``.
"""

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import jesd                                               # noqa: E402
from model import Device                                  # noqa: E402
import fixture_bench as fb                                # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def refused(fn):
    try:
        fn()
    except fb.BenchError as e:
        return str(e)
    return None


DFF = """module {n}(input clk, input d, output q);
  reg qr;
  always @(posedge clk) qr <= {rhs};
  assign q = qr;
endmodule
"""


def main():
    ok = True
    tmp = Path(tempfile.mkdtemp())

    print("A. the clock moves off a reserved pin, and nothing else does")
    text, moves = fb.bench_pins("clk 37 clk\nd 2 in\nq 44 out\n", {37})
    ok &= check(moves == [("clk", 37, 35)] and "clk  35 clk" in text,
                f"clk 37 -> 35 ({moves})")
    _, moves = fb.bench_pins("clk 37 clk\nd 2 in\nq 44 out\n", set())
    ok &= check(moves == [], "a board without the jumper keeps pin 37")
    e = refused(lambda: fb.bench_pins("d 37 in\nq 44 out\n", {37}))
    ok &= check(e is not None, f"a data input on a reserved pin is refused ({e})")
    e = refused(lambda: fb.bench_pins("clk 37 clk\na 35 in\nb 40 in\nq 44 out\n", {37}))
    ok &= check(e is not None, f"a clock with nowhere to go is refused ({e})")
    e = refused(lambda: fb.bench_pins("board breakout\nclk 38 clk\n", {37}))
    ok &= check(e is not None, f"a `board` line is refused ({e})")

    print("B. a stateful trace: power-up cells counted, loop closed")
    m = fb.prepare("dff1", out=tmp)
    ok &= check(m["stateful"] and m["assumed_powerup_cells"] == 2
                and [tuple(x) for x in m["moves"]] == [("clk", 37, 35)],
                f"dff1: {m['rows']} rows, {m['assumed_powerup_cells']} power-up-0 "
                f"cells, moves {m['moves']}")
    truth = (tmp / "dff1" / "dff1.truth").read_text().splitlines()[1:]
    ok &= check(truth[0].split()[1] == "0" and truth[1].split()[1] == "0",
                "the two rows before the first edge expect 0")

    print("C. a trace that does not return to its start is refused")
    rows = fb.stimulus(["clk", "d"], "clk", None, 8, __import__("random").Random(1))
    v = tmp / "stuck.v"
    v.write_text(DFF.format(n="stuck", rhs="1'b1"))
    e = refused(lambda: fb.stateful_expectations(v, "stuck", ["clk", "d"], ["q"],
                                                 "clk", rows))
    ok &= check(e is not None and "start state" in e, f"q stuck at 1 after the first edge ({e})")
    v.write_text(DFF.format(n="stuck", rhs="d"))
    got, assumed = fb.stateful_expectations(v, "stuck", ["clk", "d"], ["q"], "clk", rows)
    ok &= check(assumed == 2, "...and the honest flop over the same rows closes")

    print("D. an x after the first gate-high row is refused")
    v.write_text(DFF.format(n="stuck", rhs="1'bx"))
    e = refused(lambda: fb.stateful_expectations(v, "stuck", ["clk", "d"], ["q"],
                                                 "clk", rows))
    ok &= check(e is not None and "after the first" in e, f"({e})")

    print("E. --mutate counts its rows; a bad mutation is refused")
    m = fb.prepare("dff1", mutate="posedge clk=>negedge clk", out=tmp)
    ok &= check(m["mutant"]["rows_changed"] > 0
                and m["mutant"]["cells_changed"] == m["mutant"]["rows_changed"],
                f"negedge dff1 changes {m['mutant']['rows_changed']} rows, one output each")
    # minipro counts per pin: a mutant that moves several outputs in a row must
    # expect one error per output cell, not per row.
    m = fb.prepare("shared", mutate="(i0 & i1) |=>(i0 | i1) |", sample=512, out=tmp)
    ok &= check(m["mutant"]["cells_changed"] > m["mutant"]["rows_changed"],
                f"shared with its node changed: {m['mutant']['cells_changed']} cells in "
                f"{m['mutant']['rows_changed']} rows (four outputs read the node)")
    e = refused(lambda: fb.prepare("dff1", mutate="nosuch=>x", out=tmp))
    ok &= check(e is not None, f"a mutation that matches nothing is refused ({e})")
    e = refused(lambda: fb.prepare("gate2", mutate="a & b=>b & a", out=tmp))
    ok &= check(e is not None and "no row" in e, f"a mutation that changes nothing is refused ({e})")

    print("F. a bitstream driving an undeclared pin is caught")
    dev = Device("ATF1504AS")
    fuses = jesd.read_jed((tmp / "dff1" / "dff1.jed").read_bytes())[0]
    ok &= check(fb._driven_undeclared(dev, fuses, [44]) == [], "dff1 drives only q (44)")
    ok &= check(fb._driven_undeclared(dev, fuses, []) == [44],
                "with q undeclared, pin 44 is reported")

    print("G. minipro's verdict")
    ok &= check(fb.parse_result("...\nLogic test successful.\n") == (True, None), "success")
    ok &= check(fb.parse_result("Logic test failed: 28 errors encountered.") == (False, 28),
                "failure with its error count")
    ok &= check(fb.parse_result("No programmer found") == (None, None),
                "no verdict is neither pass nor fail")

    print("H. what the socket cannot run is refused by name")
    for n, why in (("io1", "io"), ("twoclk", "clock")):
        e = refused(lambda: fb.prepare(n, out=tmp))
        ok &= check(e is not None and why in e, f"{n}: {e}")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
