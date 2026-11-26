// fbposx_tb - sweeps all 64 input combinations and writes the golden truth
// table to build/fbposx.truth, which `make test` plays at the part.
//
// The expected values come from the RTL, never from a fuse map or a decode of
// the fitted netlist - a decoder that shares code with the thing under test
// cannot fail independently of it.
//
// It also reports how many rows have S=1. Every Y is S & guard, so rows with
// S=0 are all-zero and carry no information about the guards; the count is
// printed so the test's real discriminating power is visible rather than
// assumed.

`timescale 1ns/1ps

module fbposx_tb;

    reg  A, B, C, D, E, F;
    wire Y0, Y1, Y2, Y3, Y4, Y5;
    integer f, i, nS;

    fbposx dut (
        .A(A), .B(B), .C(C), .D(D), .E(E), .F(F),
        .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3), .Y4(Y4), .Y5(Y5)
    );

    // S is not a port (deliberately unpinned), so recompute it here purely for
    // the row count. This mirror is for REPORTING only - never for expected
    // values, which come from the dut's outputs.
    wire Smirror = (~A & ~B & ~C & D) |
                   (A & B & ~C & D) |
                   (~A & B & ~D) |
                   (B & C & ~D) |
                   (A & ~B & ~C & ~D) |
                   (A & ~B & C & D);

    initial begin
        $dumpfile("fbposx.vcd");
        $dumpvars(0, fbposx_tb);

        f = $fopen("fbposx.truth", "w");
        $fdisplay(f, "# ABCDEF YYYYYY   (inputs A..F  outputs Y0..Y5)");
        nS = 0;

        $display("");
        $display("  A B C D E F | Y0 Y1 Y2 Y3 Y4 Y5 | S");
        $display("  ------------+-------------------+--");

        for (i = 0; i < 64; i = i + 1) begin
            {A, B, C, D, E, F} = i[5:0];
            #10;
            if (Smirror) nS = nS + 1;
            $fdisplay(f, "%b%b%b%b%b%b %b%b%b%b%b%b",
                      A, B, C, D, E, F, Y0, Y1, Y2, Y3, Y4, Y5);
            $display("  %b %b %b %b %b %b |  %b  %b  %b  %b  %b  %b | %b",
                     A, B, C, D, E, F, Y0, Y1, Y2, Y3, Y4, Y5, Smirror);
        end

        $fclose(f);
        $display("");
        $display("golden truth table -> build/fbposx.truth");
        $display("rows with S=1 (the informative ones): %0d of 64", nS);
        $finish;
    end

endmodule
