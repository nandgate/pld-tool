// stepper - a CLOCKED test: an 8-bit counter and four derived flags.
//
// The test drives the global clock and the global clear itself, so the design
// advances only when the test says so and every state is checked
// deterministically. Nothing here depends on the board oscillator.
//
//   CLK  = TQFP 40 (GCLK2)  host-stepped
//   RSTn = TQFP 39 (CLR)    async, active low
//
// Coverage was the design driver. A plain 12-bit counter would leave the top
// bits untested without thousands of steps, so this is an 8-bit counter (every
// bit fully exercised in 256 steps) plus four derived flags that are also fully
// exercised in the same 256 steps. All twelve I/O pins therefore carry a
// signal that actually moves during the test - no pin is validated by luck.
//
// The four flags are deliberately different in character: a zero-detect, an
// XOR reduction (exercises the macrocell XOR), an AND of the extreme bits, and
// an OR of the low nibble. Any permutation of the output pins changes the
// observed pattern, so a mis-mapped pin shows up as a mismatch.
//
// SCALAR ports throughout, never a vector: Yosys writes EDIF arrays MSB-first,
// so a bus port would land on the fitter reversed. Naming each pin removes
// that whole class of silent mis-mapping.

module stepper (
    input  wire CLK,
    input  wire RSTn,
    output wire Q0, Q1, Q2, Q3, Q4, Q5, Q6, Q7,
    output wire F0, F1, F2, F3
);

    reg [7:0] cnt;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn)
            cnt <= 8'h00;
        else
            cnt <= cnt + 8'h01;
    end

    assign Q0 = cnt[0];
    assign Q1 = cnt[1];
    assign Q2 = cnt[2];
    assign Q3 = cnt[3];
    assign Q4 = cnt[4];
    assign Q5 = cnt[5];
    assign Q6 = cnt[6];
    assign Q7 = cnt[7];

    assign F0 = (cnt == 8'h00);   // zero detect
    assign F1 = ^cnt;             // parity (XOR reduction)
    assign F2 = cnt[7] & cnt[0];  // AND of the extreme bits
    assign F3 = |cnt[3:0];        // OR of the low nibble

endmodule
