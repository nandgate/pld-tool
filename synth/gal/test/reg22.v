// reg22 — GAL22V10 registered + feedback bit-exact probe (mirrors oracle/reg22.pld).
module reg22 (input wire clk, a0, output reg q0, q1);
    always @(posedge clk) begin
        q0 <= a0;
        q1 <= q0;
    end
endmodule
