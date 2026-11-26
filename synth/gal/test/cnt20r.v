// cnt20r — 3-bit up-counter with a SYNCHRONOUS reset, on the GAL20V8.
//
// The 20V8's own multi-term-carry design. probe20/cfb20/reg20 all have trivial
// single-literal cones, so without this nothing puts real combinational depth in
// front of a 20V8 flop. Sync reset for the same reason as cnt3r: the V8 family has
// no global async-reset term, and a counter with NO reset cannot be vector-tested
// at all (no way to reach a state the vectors can predict).
module cnt20r (
    input  wire clk,
    input  wire rst,
    output reg [2:0] q
);
    always @(posedge clk)
        if (rst) q <= 3'b000;
        else     q <= q + 1'b1;
endmodule
