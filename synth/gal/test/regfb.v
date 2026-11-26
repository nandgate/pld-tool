// regfb — GAL16V8 registered feedback bit-exact probe (mirrors oracle/regfb.pld).
// q1 captures the old q0 each clock -> q1's D is q0's register feedback.
module regfb (input wire clk, a0, output reg q0, q1);
    always @(posedge clk) begin
        q0 <= a0;
        q1 <= q0;
    end
endmodule
