// fbpub — reference function for the foldback-publisher fixture.
//
// READ THIS FIRST: this file is the STATEMENT OF INTENT, not the source of the
// bitstream. `fbpub.py` specifies the cover (including the publisher) directly and
// assembles it. This module exists so the intended function is written down in
// executable form, and so the bench table below can be checked against something
// other than the tool that produced the fuses. Keep the two in step by hand.
//
// WHY the cover is hand-specified. The point is to exercise `pt1_mux=flb` on
// real silicon, and the RTL flow does not publish for a design this small:
//
//   * `_extract_dual_foldbacks` only pattern-matches an OR ALREADY SPELLED OUT in
//     a cover, and only keeps a publish that lowers `_mc_demand` (cells, not
//     terms).
//   * The abc front end rarely spells one out — `_best_polarity` takes the
//     cheaper rail, and abc returns irredundant covers.
//   * The word front end spells ORs out nicely (a hold/load counter puts
//     `state[0]|state[1]` on a shared base in three cones) but the XOR
//     self-toggle then keeps every cone at ~4 terms against a capacity of 5, so
//     publishing saves terms and never a macrocell — rejected.
//
// Hand-specifying the cover isolates the fuse recipe from that reachability
// question.
//
// WHAT IS AND IS NOT UNDER TEST. Under test: the fuse recipe — PT1 steered to the
// FLB column, the literal NEGATION that makes the column read as an OR, a reader
// consuming it as one literal, and the host cell's own cover surviving its shift
// onto PT2. Not under test: whether the packer would ever choose to publish.
//
// THE PUBLISHED COLUMN. The publisher's PT1 carries the cube (a & b); the column
// its readers see is therefore the COMPLEMENT, ~(a & b) = ~a | ~b — an OR of two
// literals for the price of one product term.
//
// PINOUT: a=40, b=39, c=38, d=35; y1=13, y2=15, y3=14. The three outputs MUST
// share one block — the FLB column is block-local. See fbpub.pins.
//
// BENCH PROCEDURE — static levels, a meter is enough, no clock involved. Hold
// c = 1 and d = 1, then walk a and b:
//
//     a b | y1 y2 | y3      y1 = ~(a&b) & c      y2 = ~(a&b) & d      y3 = c
//     ----+-------+---
//     0 0 |  1  1 |  1
//     1 0 |  1  1 |  1
//     0 1 |  1  1 |  1
//     1 1 |  0  0 |  1      <- the ONLY case the published column goes low
//
// Reading a failure: y1 and y2 both stuck HIGH at a=b=1 means the column never
// asserts; both stuck LOW everywhere means it is inverted (the polarity is the
// specific thing this design exists to catch). y1 and y2 disagreeing points at
// one reader, not the column. y3 wrong while y1/y2 are right means hosting
// trampled the host's own logic (the PT2 shift).

module fbpub (
    input  wire a,
    input  wire b,
    input  wire c,
    input  wire d,
    output wire y1,
    output wire y2,
    output wire y3
);
    wire F = ~(a & b);          // the published foldback column

    assign y1 = F & c;
    assign y2 = F & d;
    assign y3 = c;              // the host cell: 2-term cover, spare PT1
endmodule
