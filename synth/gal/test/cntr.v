// cntr — 4-bit binary up-counter with a global ASYNC RESET, on the GAL22V10.
//
// Exists to close the last silicon gap: every registered design validated on a
// part so far (reg22/arst/aset/sp/regio) has a TRIVIAL next-state cone — a single
// literal, or a constant from a preset. None of them exercises real combinational
// depth feeding a flop. A counter's carry does: q[3]'s next state alone is
// q3 ^ (q2 & q1 & q0), which covers to four product terms over the fed-back Q pins.
//
// cnt22 has that carry but cannot be vector-tested: with no reset there is no way
// to put it in a state the vectors can predict. The reset here is the whole
// point: it lets the test CREATE the state it then relies on.
module cntr (
    input  wire clk,
    input  wire rst,
    output reg [3:0] q
);
    always @(posedge clk or posedge rst)
        if (rst) q <= 4'b0000;
        else     q <= q + 1'b1;
endmodule
