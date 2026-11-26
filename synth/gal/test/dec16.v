// dec16 — GAL16V8 combinational decode: single-product (bit-exact vs GALasm),
// an OR (polarity divergence -> functional match), and a complement literal.
module dec16 (
    input  wire a0, a1, a2, a3,
    output wire o0, o1, o2
);
    assign o0 =  a0 & a1;
    assign o1 =  a2 | a3;
    assign o2 = ~a0 & a3;
endmodule
