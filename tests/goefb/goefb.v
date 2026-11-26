// goefb - is a GOE net drivable from a MACROCELL, not just a pad?
//
// EN is an ordinary combinational output computing A|B. Its macrocell is forced
// onto MC11 (pad M11 = TQFP 44), one of GOE1's three feedback sources. The four
// tri-state pads are given a placeholder single-term enable so the packer will
// accept them; their `oe_mux` is then rewritten to GOE1 and GOE1's source mux to
// MC11_FB, which is the thing under test.
module goefb (
    input  wire OE,
    input  wire A,
    input  wire B,
    output wire EN,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3
);
    assign EN = A | B;                    // the computed enable, in a macrocell
    assign Y0 = OE ? A       : 1'bz;      // placeholder OE, rewritten to GOE1
    assign Y1 = OE ? B       : 1'bz;
    assign Y2 = OE ? (A & B) : 1'bz;
    assign Y3 = OE ? (A | B) : 1'bz;
endmodule
