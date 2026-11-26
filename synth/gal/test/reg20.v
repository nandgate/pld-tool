// reg20 — GAL20V8 registered + feedback bit-exact probe (mirrors oracle/reg20.pld).
module reg20 (input wire clk, a0, output reg q0, q1);
    always @(posedge clk) begin
        q0 <= a0;
        q1 <= q0;
    end
endmodule
