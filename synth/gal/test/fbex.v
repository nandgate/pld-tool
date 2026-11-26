// fbex — GAL16V8 bidirectional-feedback probe (mirrors oracle/fbex.pld).
// p13 is a tri-state I/O (data a0, OE a1); y reads p13's pad back into logic.
module fbex (
    input  wire a0, a1, a2,
    inout  wire p13,
    output wire y
);
    assign p13 = a1 ? a0 : 1'bz;
    assign y   = p13 & a2;
endmodule
