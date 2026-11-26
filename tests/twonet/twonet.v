// twonet - TWO GLOBAL CLOCK NETS in one design, with different registers on
// each.
//
// atf-fit picks the net purely from the clock signal's PIN - `assemble
// .CLOCK_PIN_TO_GCLK = {37: GCLK1, 40: GCLK2, 35: GCLK3}` - so putting the two
// clocks on pins 40 and 35 is what forces GCLK2 and GCLK3 to be used together.
//
//   CLKA = TQFP 40  -> GCLK2
//   CLKB = TQFP 35  -> GCLK3
//   RSTn = TQFP 39     global CLR
//
// GCLK1 (pin 37) is not used: on the breakout the board oscillator drives it,
// so a register on GCLK1 cannot be stepped by the test.
//
// WHY THE TWO GROUPS HAVE DIFFERENT DYNAMICS:
//
//   A0..A2   3-bit COUNTER on CLKA (GCLK2)
//   B0..B2   3-bit SHIFT REGISTER on CLKB (GCLK3)
//
// A counter and a shift register are not merely two copies of one thing - they
// move differently, so the two groups can never be confused for one another in
// the observed table, and "how many CLKA edges have happened" is readable
// directly off A0..A2 rather than inferred. That also means a mis-mapped output
// pin changes the table instead of passing by luck.
//
// THE TEST STEPS THE TWO CLOCKS IN STRICTLY SEPARATE PHASES, never both in one
// step, so each group must ADVANCE on its own clock and FREEZE on the other.
// Both failure directions are caught:
//
//   - a GCLK3 register wrongly left on GCLK2 (the template default) advances
//     during the CLKA-only phases, when it must stand still;
//   - a GCLK2 register wrongly moved to GCLK3 advances during the CLKB-only
//     phases.
//
// The only combination that is not observable is a register defaulting to
// GCLK2 when GCLK2 is the correct answer for it - which is not a fault.

module twonet (
    input  wire CLKA,
    input  wire CLKB,
    input  wire RSTn,
    input  wire DB,
    output wire A0,
    output wire A1,
    output wire A2,
    output wire B0,
    output wire B1,
    output wire B2
);

    reg [2:0] cnt;
    reg [2:0] sr;

    // ---- group A: counter on GCLK2 (pin 40) -------------------------------
    always @(posedge CLKA or negedge RSTn) begin
        if (!RSTn) cnt <= 3'd0;
        else       cnt <= cnt + 3'd1;
    end

    // ---- group B: shift register on GCLK3 (pin 35) ------------------------
    always @(posedge CLKB or negedge RSTn) begin
        if (!RSTn) sr <= 3'd0;
        else       sr <= {sr[1:0], DB};
    end

    assign A0 = cnt[0];
    assign A1 = cnt[1];
    assign A2 = cnt[2];
    assign B0 = sr[0];
    assign B1 = sr[1];
    assign B2 = sr[2];

endmodule
