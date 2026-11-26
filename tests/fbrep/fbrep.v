// fbrep — foldback-column REPLICATION across logic blocks.
//
// READ THIS FIRST: this file is the STATEMENT OF INTENT, not the source of
// the replicated bitstream. That cover is specified in
// `synth/atf-fit/designs/fbrep/fbrep.py`, which builds its `.jed`
// (`make replicated`). `make atf-fit` does fit THIS file, but the packer inlines
// F into each reader, so that bitstream has no column and no replica: it tests
// the function, not replication. This module writes the intended function down
// in executable form, so the table below can be checked against something other
// than the tool that produced the fuses. Keep the two in step by hand.
//
// WHAT IS UNDER TEST. A `MC<n>_FLB` column is block-local: it feeds only
// readers in its own block. With the three readers in three blocks, the placer
// installs ONE PUBLISHER COPY PER READING BLOCK (replica names `FB_2_F`,
// `FB_3_F`), and each copy rides free on the PT1 of the reader it serves:
//
//     F      on MC19 (block B), riding on y1
//     FB_2_F on MC46 (block C), riding on y2
//     FB_3_F on MC52 (block D), riding on y3
//
// Under test: that N copies of one cube behave as ONE signal — each copy's PT1
// steered to its own block's FLB column, each reader taking its LOCAL copy, and
// no copy trampling the cell hosting it. The single-block publisher recipe is
// `synth/atf-fit/designs/fbpub`'s; this design uses the same function, so a
// failure here that fbpub passes isolates replication:
//
//     F  = ~(a & b)      the published column (PT1 carries the cube a & b, so
//                        the column carries its complement, ~a | ~b)
//     y1 = F & c         block B
//     y2 = F & d         block C
//     y3 = F & ~c        block D
//
// y3 reads ~c where y1 reads c, so a swap between them shows on half the rows.
//
// FULL TRUTH TABLE (16 rows, exhaustive — the test walks every one):
//
//     a b c d | F | y1 y2 y3      y1 = F&c   y2 = F&d   y3 = F&~c
//     --------+---+----------
//     0 0 0 0 | 1 |  0  0  1
//     0 0 0 1 | 1 |  0  1  1
//     0 0 1 0 | 1 |  1  0  0
//     0 0 1 1 | 1 |  1  1  0
//     0 1 0 0 | 1 |  0  0  1
//     0 1 0 1 | 1 |  0  1  1
//     0 1 1 0 | 1 |  1  0  0
//     0 1 1 1 | 1 |  1  1  0
//     1 0 0 0 | 1 |  0  0  1
//     1 0 0 1 | 1 |  0  1  1
//     1 0 1 0 | 1 |  1  0  0
//     1 0 1 1 | 1 |  1  1  0
//     1 1 0 0 | 0 |  0  0  0
//     1 1 0 1 | 0 |  0  0  0
//     1 1 1 0 | 0 |  0  0  0
//     1 1 1 1 | 0 |  0  0  0   <- the four rows where the column goes low
//
// READING A FAILURE:
//   * all three outputs behave as if F were stuck at 1 (the bottom four rows
//     wrong, everything else right) — no copy asserts, nothing is published;
//   * outputs correct in ONE block and wrong in the others — copies are being
//     placed but the far ones are misrouted or mis-steered. This is the defect
//     the design exists to catch;
//   * every output inverted — the publisher's polarity is wrong (fbpub would
//     fail too);
//   * y1 and y3 both wrong only where c differs — a reader took the wrong copy.

module fbrep (
    input  wire a,
    input  wire b,
    input  wire c,
    input  wire d,
    output wire y1,
    output wire y2,
    output wire y3
);
    wire F = ~(a & b);          // published as a column in EACH reader's block

    assign y1 = F & c;
    assign y2 = F & d;
    assign y3 = F & ~c;
endmodule
