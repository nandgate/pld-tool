// cplx1 — GAL16V8 complex-mode probe (mirrors build/rev/cplx1.pld for the
// bit-exact oracle diff). Two tri-state outputs: data ANDs/ORs of primary
// inputs, output-enable a single product term (inferred from the 1'bz).
module cplx1 (
    input  wire a0, a1, a2, a3, a4, a5,
    output wire o0,     // data = a0 & a1,  OE = a2
    output wire o7      // data = a3 | a4,  OE = a5
);
    assign o0 = a2 ? (a0 & a1) : 1'bz;
    assign o7 = a5 ? (a3 | a4) : 1'bz;
endmodule
