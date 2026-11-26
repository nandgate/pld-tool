// probe22n — the active-LOW twin of probe22: one inverted output per OLMC.
//
// probe22 proves PLACEMENT on all ten macrocells, but every output there is
// active-high, and every active-low output elsewhere in the repo sits on pin
// 15, so without this design the xor(S0) bit is only driven to 0 at config
// indices 8 and 9, and a fault in active-low on OLMCs 5..9 alone would pass
// every other gate.
//
// Each output is a 3-input NAND: its active-low cover is ONE product term
// against three for active-high, so both our flow and GALasm choose active-low
// on cost. A plain `~a` will NOT do -- abc folds that into a complement
// literal and stays active-high, which is bit-different from GALasm though
// functionally identical.
module probe22n (
    input  wire a0, a1, a2, a3, a4, a5, a6, a7, a8, a9, a10,
    output wire o0, o1, o2, o3, o4, o5, o6, o7, o8, o9
);
    assign o0 = ~(a0 & a1 & a2);
    assign o1 = ~(a1 & a2 & a3);
    assign o2 = ~(a2 & a3 & a4);
    assign o3 = ~(a3 & a4 & a5);
    assign o4 = ~(a4 & a5 & a6);
    assign o5 = ~(a5 & a6 & a7);
    assign o6 = ~(a6 & a7 & a8);
    assign o7 = ~(a7 & a8 & a9);
    assign o8 = ~(a8 & a9 & a0);
    assign o9 = ~(a9 & a10 & a0);
endmodule
