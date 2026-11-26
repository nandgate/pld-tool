// cplxp — bit-exact GAL16V8 complex-mode probe (mirrors build/rev/cplxp.pld).
// O0 always-on (dragged into complex mode by O7); O7 tri-state, 2-literal OE.
// Single-literal data => active-high, so abc matches GALasm bit-for-bit.
module cplxp (
    input  wire a0, a1, a2, a3,
    output wire o0,     // = a0            (always driven; OE = VCC in complex)
    output wire o7      // = a1, OE = a2&a3
);
    assign o0 = a0;
    assign o7 = (a2 & a3) ? a1 : 1'bz;
endmodule
