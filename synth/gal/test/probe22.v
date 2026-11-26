// probe22 — GAL22V10 layout validation: one output per OLMC, all ten of them.
//
// The 22V10's descriptor tables are per-OLMC data, not code paths, so the way
// they fail is a wrong table ENTRY rather than an untaken branch. Before this
// design existed, every 22V10 oracle and toolcov case landed on pins 14-18, so
// OLMC_START_ROW[5..9], PIN_TO_COL for pins 19-23, and — because config_index
// REVERSES — the whole lower half of the config array were validated by nothing.
//
// Bit-diffed against GALasm (oracle/probe22.jed), which is an independent
// implementation of the same fuse map: a zero-diff pins every one of those
// entries to a fuse address. o9 takes a second literal on pin 13 so the last
// dedicated-input column is covered too.
module probe22 (
    input  wire a0, a1, a2, a3, a4, a5, a6, a7, a8, a9, a10,
    output wire o0, o1, o2, o3, o4, o5, o6, o7, o8, o9
);
    assign o0 = a0;
    assign o1 = a1;
    assign o2 = a2;
    assign o3 = a3;
    assign o4 = a4;
    assign o5 = a5;
    assign o6 = a6;
    assign o7 = a7;
    assign o8 = a8;
    assign o9 = a9 & a10;
endmodule
