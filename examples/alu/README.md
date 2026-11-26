# alu

A 4-bit combinational ALU: no clock, no flip-flops.

| op  | result | cout |
|-----|--------|------|
| 000 | `a + b` | carry |
| 001 | `a - b` | borrow (1 when a < b) |
| 010 | `a & b` | 0 |
| 011 | `a \| b` | 0 |
| 100 | `a ^ b` | 0 |
| 101 | `~a` | 0 |
| 110 | `a << 1` | a[3] |
| 111 | `a >> 1` | a[0] |

`zero` is high whenever the result is 0.

`make`, `make program`, `make test`: see the top-level README. The testbench
checks every case against its own model and writes all 2 048 input rows for the
socket test. `make synth` also runs `alu.ys`, a generic Yosys synthesis; its cell
table should show no flip-flops — one means the RTL infers a latch.

The outputs in `alu.pins` are spaced so the wide ones have room for their
cascade expanders; the comment there says why.
