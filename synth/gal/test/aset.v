// aset — GAL22V10 registered with a global ASYNC SET (mirrors oracle/polarity/aset.pld).
// posedge-rst async-SETS q0 to 1 and async-clears q1 to 0, off the same signal:
// both ride the one global AR term (row 0), which always clears the FLOP -- q0 is
// an active-low OLMC, so its cleared flop reads 1 at the pin.
// D cone is the same as arst (q0<=a0, q1<=q0).
module aset (input wire clk, rst, a0, output reg q0, q1);
    always @(posedge clk or posedge rst)
        if (rst) begin q0 <= 1'b1; q1 <= 1'b0; end
        else     begin q0 <= a0;   q1 <= q0;   end
endmodule
