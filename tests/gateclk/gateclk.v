// gateclk - registers clocked by a PRODUCT TERM.
//
// A register whose clock is a macrocell PRODUCT TERM (`pt4_func=clk`,
// `pt4_mux=clk_ce`) rather than one of the three global clock nets. The clock
// lives on PT4, which is not the cell's last product term, so a cover that needs
// four terms competes with the clock for its row. The design puts both cone
// widths on the same product-term clock:
//
//   S0..S3   shift register, D = sr[k-1]        -> ONE product term
//   W        D = (X0&X1)|(X1&X2)|(X2&X3)|(X3&~X0) -> FOUR product terms,
//            minimal SOP, not reducible to 3
//
// ...and makes a lost clock OBSERVABLE:
//
//   G        a register on the global clock GCLK2 (pin 40).
//
// A register whose PT4 clock is overwritten falls back to the default global
// clock, GCLK2 = pin 40, so the test steps the two clocks in separate phases:
//
//     step GATE, hold CLK  ->  S shifts, W captures, G MUST HOLD
//     step CLK,  hold GATE ->  G captures, S and W MUST HOLD
//
// W moving during the CLK-only phases while S0..S3 stay correct is the
// fingerprint of a 4-term cone that took the clock's row.
//
//   GATE  an ORDINARY I/O pin, so the fitter has no global clock net for it
//         and MUST use PT4 (pins 35/37/40 are the dedicated clock pads)
//   CLK   GCLK2, host-stepped: the control, and the fallback trap
//   RSTn  global CLR
//
// TQFP 35 is deliberately left UNDECLARED: it is CLK3, and naming it would hand
// the fitter a second global clock net it could use instead of PT4.

module gateclk (
    input  wire GATE,
    input  wire CLK,
    input  wire RSTn,
    input  wire X0,
    input  wire X1,
    input  wire X2,
    input  wire X3,
    input  wire SIN,
    output wire S0,
    output wire S1,
    output wire S2,
    output wire S3,
    output wire W,
    output wire G
);

    reg [3:0] sr;
    reg       wr;
    reg       gr;

    // ---- product-term clock, ONE-term cones (designs/ptclk's case) --------
    always @(posedge GATE or negedge RSTn) begin
        if (!RSTn) sr <= 4'd0;
        else       sr <= {sr[2:0], SIN};
    end

    // ---- product-term clock, FOUR-term cone (see designs/ptclk4) ----------
    // BOTH POLARITIES must need four terms, and that is not a detail - it is
    // the difference between exercising #29 and not exercising it.
    //
    // The first function tried here was (X0&X1)|(X1&X2)|(X2&X3)|(X3&~X0):
    // minimal SOP exactly 4 terms, which looked right. But the packer is free
    // to implement the COMPLEMENT and flip xor_invert, and that function's
    // complement minimises to THREE. atf-fit duly emitted `W ... (3 PTs,
    // pt-clk GATE, inverted)` - a cover that fits PT1..PT3, never contends for
    // PT4, and so could not have tripped the defect however broken the packer
    // was. A four-term function is not enough; it has to be four terms
    // whichever way the packer turns it.
    //
    // f = 0x02ef has |SOP(f)| = |SOP(~f)| = 4, so the fourth term must land on
    // PT5 - the last free sum row once PT4 holds the clock - no matter which
    // polarity is chosen. It is also not invariant under any non-identity
    // permutation of X0..X3, so a swapped pair of input pins changes the
    // observed table rather than passing by luck.
    //
    //   f  = ~X2&~X3 | X0&~X3 | X0&~X1&~X2 | X1&~X3
    //   ~f = ~X0&~X1&X2 | ~X0&X3 | X1&X3 | X2&X3
    always @(posedge GATE or negedge RSTn) begin
        if (!RSTn) wr <= 1'b0;
        else       wr <= (~X2 & ~X3) | (X0 & ~X3) | (X0 & ~X1 & ~X2) | (X1 & ~X3);
    end

    // ---- REAL global clock (GCLK2 = pin 40) - control, and the trap -------
    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) gr <= 1'b0;
        else       gr <= X0 ^ X3;
    end

    assign S0 = sr[0];
    assign S1 = sr[1];
    assign S2 = sr[2];
    assign S3 = sr[3];
    assign W  = wr;
    assign G  = gr;

endmodule
