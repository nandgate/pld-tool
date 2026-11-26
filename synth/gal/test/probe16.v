// probe16 — GAL16V8 layout validation: 8 single-literal outputs, one per OLMC.
// Bit-diffed against GALasm's simple-mode output to prove the gal16v8 fuse model
// (row->OLMC map, PIN_TO_COL, XOR/AC1/PT/SYN/AC0). Inputs on pins 2-9, outputs
// on pins 12-19.
module probe16 (
    input  wire a0, a1, a2, a3, a4, a5, a6, a7,
    output wire o0, o1, o2, o3, o4, o5, o6, o7
);
    assign o0 = a0;
    assign o1 = a1;
    assign o2 = a2;
    assign o3 = a3;
    assign o4 = a4;
    assign o5 = a5;
    assign o6 = a6;
    assign o7 = a7;
endmodule
