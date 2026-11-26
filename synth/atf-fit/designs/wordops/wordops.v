// wordops - every comparison and shift `words.py` elaborates.
//
// PROOF FIXTURE ONLY: it has no `.pins` and is never fitted. Its whole job is to
// give `test_words_equiv.py`'s Yosys miter + SAT proof something that exercises
// each elaborator, including the corners that a hand-picked sample misses:
//
//   * signed compares (both operands signed -> the sign-bit bias)
//   * compares against a CONSTANT, which is the case real RTL actually writes
//   * a shift by a variable, and by a constant (which should cost no logic)
//   * an arithmetic right shift, whose fill is the sign bit
//   * a shift amount WIDER than log2(width), which must flush rather than wrap
//   * operands of unequal width, so the extension rules are checked too
//   * MIXED signedness, where Verilog says the compare is unsigned and the
//     sign-bit bias must not be applied

module wordops(
    input  [3:0] a,
    input  [3:0] b,
    input  [1:0] s,
    output lt, le, gt, ge,
    output slt, sle, sgt, sge,
    output ltk, gek, gtk, lek,
    output [3:0] shr_v, shl_v, sshr_v,
    output [3:0] shr_k, shl_k,
    output [3:0] shr_big,
    output [4:0] shr_wide,
    output       ltw,
    output       mixlt, mixge
);
    assign lt  = a <  b;
    assign le  = a <= b;
    assign gt  = a >  b;
    assign ge  = a >= b;

    assign slt = $signed(a) <  $signed(b);
    assign sle = $signed(a) <= $signed(b);
    assign sgt = $signed(a) >  $signed(b);
    assign sge = $signed(a) >= $signed(b);

    assign ltk = a <  10;
    assign gek = a >= 3;
    assign gtk = a >  6;
    assign lek = a <= 12;

    assign shr_v  = a >> s;
    assign shl_v  = a << s;
    assign sshr_v = $signed(a) >>> s;

    assign shr_k  = a >> 2;                  // constant amount: pure wiring
    assign shl_k  = a << 1;

    assign shr_big  = a >> b;                // amount wider than log2(4)
    assign shr_wide = {1'b0, a} >> s;        // Y wider than A
    assign ltw      = {1'b0, a} < b;         // unequal operand widths

    // MIXED signedness. yosys resolves Verilog's
    // rule when it builds the cell, so these arrive as PLAIN UNSIGNED compares —
    // A_SIGNED=B_SIGNED=0, not a mixed pair. No `$lt`-family cell in this file
    // has mismatched flags, and none can be made to. Kept because the negative
    // result is the useful part: `words.py`'s mixed-sign branch is unreachable
    // from RTL and is not covered by any proof here.
    assign mixlt    = $signed(a) <  b;
    assign mixge    = a >= $signed(b);
endmodule
