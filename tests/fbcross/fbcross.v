// fbcross - CROSS-BLOCK SHARED LOGIC: one shared sub-expression whose readers
// are pinned into FOUR DIFFERENT LOGIC BLOCKS.
//
// The fabric's only logic-SHARING mechanism, foldback (`pt1_mux=flb`), is
// BLOCK-LOCAL - a published cube is a literal only inside its own LAB. A buried
// macrocell, by contrast, feeds back through the UIM and is visible everywhere,
// but costs a whole macrocell. With readers in four blocks the packer must
// choose: replicate a foldback per block, or spend one buried macrocell and
// reach everyone through the UIM.
//
// This design does NOT assert which choice is right. It pins the readers apart,
// lets the packer decide, and checks the silicon agrees with the RTL either
// way. What the choice WAS is read out of the fit report, not out of the test.
//
// SIZING - why sharing is forced rather than merely available:
//
//   S has a minimal sum-of-products of SEVEN product terms (verified by exact
//   set cover over its prime implicants). A macrocell natively holds FIVE. So
//   `Y = S & guard` cannot be flattened into any single macrocell: every one
//   of the six readers needs the shared node, an expander, or a cascade. A
//   4-term S would have let the packer distribute it into each reader and
//   share nothing.
//
// SELF-DIAGNOSIS - no mis-mapped pin can pass by luck:
//
//   S is ASYMMETRIC under all 23 non-identity permutations of A,B,C,D, so a
//   swapped input among those four changes the truth table. E and F are
//   distinguished by the guards: swapping them maps Y0<->Y2 and Y1<->Y3, which
//   changes the observed columns. The six guards are pairwise distinct
//   functions of (E,F), so no permutation of the outputs reproduces the table.
//
// S is deliberately NOT given a pin. A pinned S would be a macrocell output
// fed back through the UIM - globally visible to every block - which answers
// the question by construction and tests nothing (`fbobs` does pin it).

module fbcross (
    input  wire A,
    input  wire B,
    input  wire C,
    input  wire D,
    input  wire E,
    input  wire F,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3,
    output wire Y4,
    output wire Y5
);

    // 7-term shared cone. Do not "simplify" this - the term count is the
    // point, and anything <= 5 terms lets the packer skip sharing entirely.
    wire S = (A & B & C)          |
             (B & ~C & ~D)        |
             (A & C & ~D)         |
             (A & ~B & ~C & D)    |
             (~A & ~B & C & D)    |
             (~A & ~C & ~D)       |
             (~A & B & ~C);

    // Six readers of S, each with a distinct guard over E and F. The pins put
    // these in four different blocks - see fbcross.pins.
    assign Y0 = S & E;
    assign Y1 = S & ~E;
    assign Y2 = S & F;
    assign Y3 = S & ~F;
    assign Y4 = S & (E ^ F);
    assign Y5 = S & ~(E ^ F);

endmodule
