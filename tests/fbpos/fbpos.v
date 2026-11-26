// fbpos - fbcross with the shared cone's POLARITY FLIPPED.
//
// fbcross's cone is cheaper complemented (SOP(S) = 7 terms, SOP(~S) = 5), so the
// packer emits it inverted, through the macrocell's `invert`. This cone is the
// other way round - SOP(S) = 6, SOP(~S) = 7 - so the packer emits it WITHOUT
// inversion. Same six readers, same guards, same pins: the pair covers the
// shared node with and without inversion.
//
// Still > 5 terms, so a shared node is still forced rather than distributed
// into the readers. Still asymmetric under all 23 non-identity permutations of
// A..D, so a swapped input pin cannot pass by luck.

module fbpos (
    input  wire A, input wire B, input wire C, input wire D,
    input  wire E, input wire F,
    output wire Y0, output wire Y1, output wire Y2,
    output wire Y3, output wire Y4, output wire Y5
);
    wire S = (~A & ~B & ~C & D) |
             (A & B & ~C & D) |
             (~A & B & ~D) |
             (B & C & ~D) |
             (A & ~B & ~C & ~D) |
             (A & ~B & C & D);

    assign Y0 = S & E;
    assign Y1 = S & ~E;
    assign Y2 = S & F;
    assign Y3 = S & ~F;
    assign Y4 = S & (E ^ F);
    assign Y5 = S & ~(E ^ F);
endmodule
