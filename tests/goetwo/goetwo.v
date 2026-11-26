// goetwo - TWO computed output enables in one design.
//
// An enable wider than one AND term cannot sit on a pad's PT5; a macrocell
// computes it and one of the six global OE nets (GOE1..GOE6) carries it to the
// pads. goewide uses one such net; this design needs two at once: `A | B`
// enables Y0/Y1 and `C | D` enables Y2/Y3, so the two groups must land on two
// different nets, each driven by its own buried macrocell.
//
// The outputs are four different functions of E, A and C, so a pad swapped
// with another changes the observed table.

module goetwo (
    input  wire A,
    input  wire B,
    input  wire C,
    input  wire D,
    input  wire E,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3
);
    wire en1 = A | B;                     // an OR, not an AND: needs a GOE
    wire en2 = C | D;                     // and a second one
    assign Y0 = en1 ? E       : 1'bz;
    assign Y1 = en1 ? (A ^ E) : 1'bz;
    assign Y2 = en2 ? ~E      : 1'bz;
    assign Y3 = en2 ? (C & E) : 1'bz;
endmodule
