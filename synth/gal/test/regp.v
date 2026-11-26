// regp — GAL16V8 registered-mode bit-exact probe: two D-FFs, single-literal D.
module regp (input wire clk, a0, a1, output reg q0, q1);
    always @(posedge clk) begin
        q0 <= a0;
        q1 <= a1;
    end
endmodule
