// toolcov: two clock domains — the GAL has ONE global register clock, so the
// GAL assembler must reject a design with two distinct clocks (front.py passes
// it on; the device decides).
module reg_2clk (input wire clk0, clk1, d, output reg q0, q1);
    always @(posedge clk0) q0 <= d;
    always @(posedge clk1) q1 <= q0;
endmodule
