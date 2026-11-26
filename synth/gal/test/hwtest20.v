// hwtest20 — GAL20V8B simple-mode combinational bring-up.
//
// Same 4-in/4-out sweep rig as the 22V10 hwtest (low nibble driven, high nibble
// read). It is the 20V8 arm of that rig, so it
// proves the fundamentals GALasm-free and model-free:
//
//   y0 = AND(a)   high only at a = 1111        (catches stuck-high)
//   y1 = OR(a)    low  only at a = 0000        (catches stuck-low)
//   y2 = XOR(a)   parity — 8 product terms, which FILLS a simple-mode OLMC
//                 exactly (all 8 rows), so a correct read proves the full OR
//                 plane on hardware
//   y3 = a0       pass-through (must track a0; the net_names-fix path on silicon)
module hwtest20 (
    input  wire [3:0] a,
    output wire [3:0] y
);
    assign y[0] = a[0] & a[1] & a[2] & a[3];
    assign y[1] = a[0] | a[1] | a[2] | a[3];
    assign y[2] = a[0] ^ a[1] ^ a[2] ^ a[3];
    assign y[3] = a[0];
endmodule
