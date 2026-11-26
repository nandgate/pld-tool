// odrain — the `opencol` pin attribute (open-drain output).
//
// `opencol` is one macrocell fuse (`output_driver`); this design checks that it
// does what the database says it does.
//
// THE SHAPE. Two outputs, the SAME function of the same input, differing only in
// their `.pins` attribute:
//
//     y_pp = a     push-pull  (the control, in the same bitstream)
//     y_od = a     opencol    (the cell under test)
//
// A single bitstream carrying both is what makes the comparison mean something:
// nothing but the one fuse differs.
//
// The difference is output IMPEDANCE at logic 1: push-pull drives high,
// open-drain lets go. minipro plays every vector twice, pulled up then pulled
// down, so at a = 1 the push-pull pad reads `H` and the open-drain pad reads `Z`
// (odrain_tb.v).

module odrain (
    input  wire a,
    output wire y_pp,
    output wire y_od
);
    assign y_pp = a;
    assign y_od = a;
endmodule
