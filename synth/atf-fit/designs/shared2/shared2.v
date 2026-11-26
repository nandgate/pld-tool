// shared2 - like `shared`, but every one of the 28 general-purpose I/O is
// occupied (20 inputs + 8 outputs), so the fitter has NO spare bonded pin to park
// the shared node on and must use an UNBONDED macrocell: a buried combinational
// node.
//
// `c` is 8 product terms shared by 8 consumers: duplicating costs 8x2 = 16
// macrocells, sharing costs 2 (c + one cascade expander) + 8 = 10.

module shared2(input i0, input i1, input i2, input i3, input i4, input i5, input i6, input i7, input i8, input i9, input i10, input i11, input i12, input i13, input i14, input i15, input s0, input s1, input s2, input s3, output y0, output y1, output y2, output y3, output y4, output y5, output y6, output y7);
    wire c = (i0 & i1) | (i2 & i3) | (i4 & i5) | (i6 & i7) | (i8 & i9) | (i10 & i11) | (i12 & i13) | (i14 & i15);
    assign y0 = c & s0;
    assign y1 = c & s1;
    assign y2 = c & s2;
    assign y3 = c & s3;
    assign y4 = c & s0;
    assign y5 = c & s1;
    assign y6 = c & s2;
    assign y7 = c & s3;
endmodule
