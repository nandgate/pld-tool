// posclk - `negclk` clocked on the RISING edge: the control for the falling-edge
// designs. A two-stage shift register, S <= Q <= D, with an async clear on GCLR,
// on the same pins as negclk.
//
// WHY TWO STAGES AND NOT ONE. With a single flop, a bitstream that clocked on
// the WRONG edge would still track D one vector later and could pass a lazily
// written sequence. The stimulus changes D *between* the two edges of one
// clock pulse, so a posedge build and a negedge build capture different values —
// that is what makes this design about polarity rather than about registers.

module posclk(input CLK, input RSTn, input D, output reg Q, output reg S);
    always @(posedge CLK or negedge RSTn)
        if (!RSTn) begin
            Q <= 1'b0;
            S <= 1'b0;
        end else begin
            Q <= D;
            S <= Q;
        end
endmodule
