// wide11 - ELEVEN product terms, more than two macrocells can hold: a cascade
// chain MORE THAN ONE stage deep. y is forced onto pin 44 (pad M11 / MC11); the
// chain runs n -> n+1, so the expanders must be MC10 and MC9.
// Signal names are i0..: a signal named `q` collides with the prjbureau cells'
// output port Q.

module wide11(input i0, input i1, input i2, input i3, input i4, input i5, input i6, input i7, input i8, input i9, input i10, input i11, input i12, input i13, input i14, input i15, input i16, input i17, input i18, input i19, input i20, input i21, output y);
    assign y = (i0 & i1) | (i2 & i3) | (i4 & i5) | (i6 & i7) | (i8 & i9) | (i10 & i11) | (i12 & i13) | (i14 & i15) | (i16 & i17) | (i18 & i19) | (i20 & i21);
endmodule
