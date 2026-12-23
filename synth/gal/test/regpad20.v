// regpad20 — regpad on the GAL20V8, with a synchronous reset (the V8 has no
// asynchronous one). B must fit as a combinational copy of Q's pin.
module regpad20 (input wire CLK, input wire RST, input wire WE, input wire OE,
                output reg Q, inout wire B);
    always @(posedge CLK)
        if (RST)     Q <= 1'b0;
        else if (WE) Q <= B;
    assign B = OE ? Q : 1'bz;
endmodule
