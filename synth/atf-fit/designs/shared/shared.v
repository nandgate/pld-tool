// shared - one WIDE sub-expression read by four consumers.
//
// `c` is an 8-product-term OR. Duplicating it into each output costs 8 PTs per
// output = 2 macrocells each (5 + a cascade expander) = 8 macrocells. Sharing it
// as ONE buried combinational node costs 2 macrocells for `c` plus 1 per output =
// 6. So a fitter that shares should share here.
//
// Names avoid `q`: a signal named q collides with the prjbureau cell port Q.

module shared(input i0, input i1, input i2, input i3, input i4, input i5, input i6, input i7, input i8, input i9, input i10, input i11, input i12, input i13, input i14, input i15, input s0, input s1, input s2, input s3, output y0, output y1, output y2, output y3);
    wire c = (i0 & i1) | (i2 & i3) | (i4 & i5) | (i6 & i7) | (i8 & i9) | (i10 & i11) | (i12 & i13) | (i14 & i15);
    assign y0 = c & s0;
    assign y1 = c & s1;
    assign y2 = c & s2;
    assign y3 = c & s3;
endmodule
