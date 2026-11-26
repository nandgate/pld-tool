// onebit - one-bit vector ports ([0:0]) named `a[0]` and `y[0]` in the pin
// file, beside a scalar (`b`, `z`) and a two-bit bus (`c`).
module onebit(input [0:0] a, input b, input [1:0] c, output [0:0] y, output z);
    assign y = a & b;
    assign z = a | c[1];
endmodule
