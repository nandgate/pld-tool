// arstn — arst with an ACTIVE-LOW async reset (mirrors oracle/arstn.pld): rstn low
// clears both flops. The AR product term is the complement literal, /RSTN.
module arstn (input wire clk, rstn, a0, output reg q0, q1);
    always @(posedge clk or negedge rstn)
        if (!rstn) begin q0 <= 1'b0; q1 <= 1'b0; end
        else       begin q0 <= a0;   q1 <= q0;   end
endmodule
