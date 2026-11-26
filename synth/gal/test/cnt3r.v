// cnt3r — 3-bit up-counter with a SYNCHRONOUS reset, on the GAL16V8.
//
// The V8 sibling of cntr, and it exists for the same reason: cnt3 has real carry
// depth feeding its flops but cannot be vector-tested, because with no reset
// there is no way to put it in a state the vectors can predict.
//
// The V8 has no global async-reset term at all (that is a 22V10 feature), so the
// reset here is SYNCHRONOUS: dffunmap folds it into the D cone as product terms,
// which is the ordinary V8 idiom. It still establishes state -- one clock with
// rst high drives every D to 0 regardless of the unknown current value -- so from
// that vector on the whole sequence is predictable.
module cnt3r (
    input  wire clk,
    input  wire rst,
    output reg [2:0] q
);
    always @(posedge clk)
        if (rst) q <= 3'b000;
        else     q <= q + 1'b1;
endmodule
