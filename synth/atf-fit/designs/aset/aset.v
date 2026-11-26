// aset - async-SET register, realized BURIED (the mirror of dffr's async reset).
//
// The ATF15xx fabric has no global preset net (only GCLR), so an async set is a
// per-macrocell PT5 product term (pt5_mux=as_oe, pt5_func=as).
//
// A pad and an async set do NOT conflict: once `pt5_func=as`, `oe_mux=VCC_pt5`
// reads as plain VCC, so the output stays permanently enabled and PT5 is free to
// carry the set term (`designs/asetpin`). Only a *tri-state* pad conflicts (see
// designs/asettri). `tests/setclr` carries the pinned and buried shapes side by
// side.
//
// This DUT is the BURIED case: `s` async-sets to 1 and is READ THROUGH THE
// ARRAY by two combinational outputs, so the packer buries it (feeds the array
// via MC_FB) and y/z read it.

module aset(input clk, input rstn, input a, input b,
            output y, output z);
    reg s;
    always @(posedge clk or negedge rstn)
        if (!rstn) s <= 1'b1;     // async SET to 1
        else       s <= a;
    assign y = s & b;             // read s through a product term -> s is buried
    assign z = s | b;
endmodule
