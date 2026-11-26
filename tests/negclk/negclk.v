// negclk - a two-stage shift register clocked on the FALLING edge.
//
//   S <= Q <= D, all on the falling edge, with an async clear on GCLR.
//
// Each global clock net (GCLK1/2/3) has an `invert` fuse; a falling-edge
// register sets it.
//
// WHY TWO STAGES AND NOT ONE. With a single flop, a bitstream that clocked on
// the WRONG edge would still track D one vector later and could pass a lazily
// written sequence. The stimulus changes D *between* the two edges of one
// clock pulse, so a posedge build and a negedge build capture different values —
// that is what makes this design about polarity rather than about registers.

module negclk(input CLK, input RSTn, input D, output reg Q, output reg S);
    always @(negedge CLK or negedge RSTn)
        if (!RSTn) begin
            Q <= 1'b0;
            S <= 1'b0;
        end else begin
            Q <= D;
            S <= Q;
        end
endmodule
