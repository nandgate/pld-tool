// Transparent latch, gate on an ordinary I/O pad -> the gate takes PT4
// (`pt4_func=clk`), the product-term clock path. The companion `latch1` is the
// same function with the gate on a dedicated clock pin, where it rides a global
// net and costs no product term.
//
// `qout`, not `q`: a net named `q` collides with the prjbureau cell port `Q`.

module latch2 (
    input  wire d,
    input  wire en,
    output wire qout
);
    reg latched;
    always @* if (en) latched = d;
    assign qout = latched;
endmodule
