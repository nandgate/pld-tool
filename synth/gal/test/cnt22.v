// cnt22 — 3-bit binary up-counter on GAL22V10 (register feedback, multi-term
// next-state; mirrors oracle/cnt22.pld).
module cnt22 (input wire clk, output reg [2:0] q);
    always @(posedge clk) q <= q + 1'b1;
endmodule
