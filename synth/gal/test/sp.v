// sp — GAL22V10 registered with global SYNCHRONOUS PRESET (mirrors oracle/sp.pld).
// On the clock edge, `pre` sets both flops to 1; maps to the shared SP product
// term (row 131). D cone is the same as reg22 (Q0<=A0, Q1<=Q0). All registered
// flops share the one `pre` condition — SP is a single global term.
module sp (input wire clk, pre, a0, output reg q0, q1);
    always @(posedge clk)
        if (pre) begin q0 <= 1'b1; q1 <= 1'b1; end
        else     begin q0 <= a0;   q1 <= q0;   end
endmodule
