// dlatch - TRANSPARENT LATCHES.
//
// The macrocell's `storage` fuse has exactly two values, `dff` and `latch`;
// this design uses `latch`. A latch and the same design written
// `always @(posedge en)` differ in ONE fuse, so the gate travels the clock path
// and the rest of the cell is the register configuration unchanged.
//
// TWO latches, because the fabric has two ways to deliver a gate and they are
// different hardware:
//
//   lat_g   gated by `en_g` on a dedicated clock pin -> a GLOBAL clock net,
//           no product term spent
//   lat_p   gated by `en_p` on an ordinary I/O pad   -> PT4 (`pt4_func=clk`),
//           the product-term clock path
//
// `lat_p` latches the COMPLEMENT so the two outputs disagree while both are
// transparent. That is deliberate: with both latching `d` the table would be
// unchanged by swapping the two output pins, and a mis-mapped pin would pass.

module dlatch (
    input  wire d,
    input  wire en_g,
    input  wire en_p,
    output wire q_glob,
    output wire q_pt
);

    reg lat_g;
    reg lat_p;

    always @* if (en_g) lat_g =  d;
    always @* if (en_p) lat_p = ~d;

    assign q_glob = lat_g;
    assign q_pt   = lat_p;

endmodule
