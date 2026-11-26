// fbposx - `fbpos` with the three output pairs' POLARITIES SWAPPED. Nothing
// else differs: same cone, same pins, same buried structure, same six readers
// spanning four blocks.
//
// Each output pair trades sides, so on the SAME input rows the 1s move from
// Y1/Y3/Y5 to Y0/Y2/Y4, while every S=0 row still reads `000000`, so the number
// of pins driven high per row is unchanged:
//
//   fbpos   row with S=1,E=0,F=0  ->  010101
//   fbposx  the same row          ->  101010
//
// So the pair tells apart a fault bound to the input rows (it stays on the same
// rows), one bound to particular readers (it stays on the same pins) and one
// bound to the output pattern (it follows 010101 onto other rows). The
// expectations move with the design: build/fbposx.truth is written from THIS
// file, never compared against fbpos's table.

module fbposx (
    input  wire A, input wire B, input wire C, input wire D,
    input  wire E, input wire F,
    output wire Y0, output wire Y1, output wire Y2,
    output wire Y3, output wire Y4, output wire Y5
);
    // The cone, character for character as in fbpos.v.
    wire S = (~A & ~B & ~C & D) |
             (A & B & ~C & D) |
             (~A & B & ~D) |
             (B & C & ~D) |
             (A & ~B & ~C & ~D) |
             (A & ~B & C & D);

    // The ONLY difference from fbpos: each pair's two halves are exchanged.
    assign Y0 = S & ~E;             // fbpos: S &  E
    assign Y1 = S &  E;             // fbpos: S & ~E
    assign Y2 = S & ~F;             // fbpos: S &  F
    assign Y3 = S &  F;             // fbpos: S & ~F
    assign Y4 = S & ~(E ^ F);       // fbpos: S &  (E ^ F)
    assign Y5 = S &  (E ^ F);       // fbpos: S & ~(E ^ F)
endmodule
