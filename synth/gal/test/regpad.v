// regpad — GAL22V10 flip-flop that drives a bus pin through its own enable, where
// the design also reads that pin. A registered cell feeds back its flip-flop, not
// its pin, so B must fit as a combinational copy of Q's pin for a write to take
// the bus.
module regpad (input wire CLK, input wire RST, input wire WE, input wire OE,
               output reg Q, inout wire B);
    always @(posedge CLK or posedge RST)
        if (RST)     Q <= 1'b0;
        else if (WE) Q <= B;
    assign B = OE ? Q : 1'bz;
endmodule
