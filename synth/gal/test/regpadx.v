// regpadx — a bus pin that is read, behind a flip-flop with no pin of its own.
// A registered cell feeds back its flip-flop, not its pin, so the assembler
// must refuse it by name.
module regpadx (input wire CLK, input wire RST, input wire WE, input wire OE,
                inout wire B);
    reg q;
    always @(posedge CLK or posedge RST)
        if (RST)     q <= 1'b0;
        else if (WE) q <= B;
    assign B = OE ? q : 1'bz;
endmodule
