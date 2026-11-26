// regmix — GAL16V8 registered-mode: c0 combinational (OE row + 7), q1 registered.
module regmix (input wire clk, a0, a1, a2, output c0, output reg q1);
    assign c0 = a0 & a2;
    always @(posedge clk) q1 <= a1;
endmodule
