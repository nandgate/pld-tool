// blkone - five readers of one buried cone, ALL IN THE CONE'S OWN BLOCK.
//
// `tests/blkfour/` is the same RTL with the five readers spread over four
// blocks, so the pair separates block-local from cross-block reads of one
// buried cell. The cone is `fbpos`'s.
//
//   E=0, F=0 and S=1  ->  Y0..Y3,Y5 = 0 1 0 1 1

module blkone (
    input  wire A, input wire B, input wire C, input wire D,
    input  wire E, input wire F,
    output wire Y0, output wire Y1, output wire Y2,
    output wire Y3, output wire Y5
);
    wire S = (~A & ~B & ~C & D) |
             (A & B & ~C & D) |
             (~A & B & ~D) |
             (B & C & ~D) |
             (A & ~B & ~C & ~D) |
             (A & ~B & C & D);

    assign Y0 = S &  E;
    assign Y1 = S & ~E;
    assign Y2 = S &  F;
    assign Y3 = S & ~F;
    assign Y5 = S & ~(E ^ F);
endmodule
