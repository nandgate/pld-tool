// cfb20 — GAL20V8 complex + feedback bit-exact probe (mirrors oracle/cfb20.pld).
module cfb20 (
    input  wire a0, a1, a2,
    inout  wire p16,        // tri-state I/O: data a0, OE a1
    output wire y,          // = p16 & a2  (reads p16 feedback, col 30)
    output wire o           // = a0        (always-on in complex mode)
);
    assign p16 = a1 ? a0 : 1'bz;
    assign y   = p16 & a2;
    assign o   = a0;
endmodule
