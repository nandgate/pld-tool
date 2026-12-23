// asetn — aset with an ACTIVE-LOW control (mirrors oracle/asetn.pld): rstn low sets
// q0 to 1 and clears q1 to 0, both through the AR term /RSTN.
module asetn (input wire clk, rstn, a0, output reg q0, q1);
    always @(posedge clk or negedge rstn)
        if (!rstn) begin q0 <= 1'b1; q1 <= 1'b0; end
        else       begin q0 <= a0;   q1 <= q0;   end
endmodule
