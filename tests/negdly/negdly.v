// negdly - `negclk` with a DELIBERATE EXTRA LOGIC LEVEL in the Q->S path.
//
// It adds delay between Q's macrocell and S's data input, with the logical
// function unchanged. Q and S stay on `negclk`'s exact pins (44 and 43), so the
// only difference from negclk is the inserted level.
//
// WHY `Q ^ G ^ H ^ I` AND NOT `(* keep *)` ON A BUFFER. `(* keep *)` does not
// stop this packer folding an intermediate node away. What forces a separate
// cell is SIZING. A 4-input XOR has a minimal sum-of-products of EIGHT product
// terms (parity functions have 2^(n-1) prime implicants, every one a
// full-width term), and a macrocell natively holds FIVE. So Qd cannot be
// inlined into S's macrocell: it must be published as a foldback or spent on a
// buried cell, and either way Q traverses something before it reaches S.
//
// G, H and I are REAL INPUT PINS held at 0 for the whole trace, so
//   Qd = Q ^ 0 ^ 0 ^ 0 = Q
// and the design is functionally identical to `negclk`. They are inputs rather
// than constants precisely so the optimiser cannot fold them: a constant would
// collapse the XOR and the extra level with it. The testbench asserts the
// resulting trace matches `negclk`'s, so "functionally identical" is checked
// rather than argued.
//
// READ THE FIT REPORT BEFORE TRUSTING A RESULT: the premise is that an extra
// cell lands in the Q->S path. If the fit shows S reading `M11_PAD` directly --
// Q's pin, as `negclk` does -- then nothing was inserted.

module negdly(input CLK, input RSTn, input D,
              input G, input H, input I,
              output reg Q, output reg S);

    // == Q while G=H=I=0. Eight product terms: too wide to inline.
    wire Qd = Q ^ G ^ H ^ I;

    always @(negedge CLK or negedge RSTn)
        if (!RSTn) begin
            Q <= 1'b0;
            S <= 1'b0;
        end else begin
            Q <= D;
            S <= Qd;
        end
endmodule
