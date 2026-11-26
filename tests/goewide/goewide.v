// goewide - an output enable that is NOT a single AND term.
//
// `A | B` cannot sit on PT5 (one product term), so a macrocell computes the
// enable and one of the six GOE nets carries it to every pad (`tests/goefb`
// checks that a GOE net can be driven from a macrocell).
//
// All four pads share ONE enable, so they must share one macrocell and one net —
// which is the reason the hardware has six global nets rather than a term per
// pin. The data cones differ so the pads are individually observable.

module goewide (
    input  wire A,
    input  wire B,
    input  wire C,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3
);
    wire en = A | B;                      // NOT an AND: the whole point

    assign Y0 = en ? C       : 1'bz;
    assign Y1 = en ? (A & C) : 1'bz;
    assign Y2 = en ? (B & C) : 1'bz;
    assign Y3 = en ? (A ^ C) : 1'bz;
endmodule
