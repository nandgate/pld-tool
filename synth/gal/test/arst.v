// arst — GAL22V10 registered with global ASYNC RESET (mirrors oracle/arst.pld).
// posedge-rst async-clears both flops to 0; maps to the shared AR product term
// (row 0). D cone is the same as the reset-free reg22 (Q0<=A0, Q1<=Q0).
module arst (input wire clk, rst, a0, output reg q0, q1);
    always @(posedge clk or posedge rst)
        if (rst) begin q0 <= 1'b0; q1 <= 1'b0; end
        else     begin q0 <= a0;   q1 <= q0;   end
endmodule
