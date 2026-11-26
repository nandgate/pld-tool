// cnt3 — 3-bit binary up-counter (register feedback, multi-term next-state).
module cnt3 (input wire clk, output reg [2:0] q);
    always @(posedge clk) q <= q + 1'b1;
endmodule
