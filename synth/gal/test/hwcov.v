// hwcov — combinational hardware coverage design for the ATF22V10.
//
// Same pins as hwtest (inputs 2-5, outputs 14-17). It puts on silicon the output
// paths hwtest never exercises, and that the model-based verify.py cannot check
// (verify.py builds its reference from the same assembler resolution):
//
//   y0 = a0     pass-through  -> must track a0   (on-silicon proof of the
//                                                 net_names fix: `y=a` had been
//                                                 assembling to `y=y`)
//   y1 = ~a0    inverter      -> inverse of a0
//   y2 = 1'b0   constant 0    -> always low
//   y3 = 1'b1   constant 1    -> always high
//
// a[1], a[2], a[3] are driven by the harness but unused by the logic; they only
// appear in the low-nibble loopback.
module hwcov (
    input  wire [3:0] a,
    output wire [3:0] y
);
    assign y[0] =  a[0];
    assign y[1] = ~a[0];
    assign y[2] = 1'b0;
    assign y[3] = 1'b1;
endmodule
