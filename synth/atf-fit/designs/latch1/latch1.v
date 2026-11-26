// Transparent latch, gate on a dedicated clock pin -> the gate rides a GLOBAL
// clock net. The companion `latch2` is the same function with the gate on an
// ordinary pad, which costs PT4 instead.
//
// `qout`, not `q`: a net named `q` collides with the prjbureau cell port `Q`.

module latch1 (
    input  wire d,
    input  wire en,
    output wire qout
);
    reg latched;
    always @* if (en) latched = d;
    assign qout = latched;
endmodule
