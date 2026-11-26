// cmpshift_tb - sweeps all 256 input combinations and writes the golden truth
// table to build/cmpshift.truth. Expectations come from the RTL, never from the
// fuse map.
//
// Column order matches cmpshift.pins: inputs A0..A3,B0..B3 then outputs
// LT,LE,SGT,LTK,GEK,SH0,SH1,SH2.
`timescale 1ns/1ps
module cmpshift_tb;
    reg  [3:0] a, b;
    wire LT, LE, SGT, LTK, GEK, SH0, SH1, SH2;
    integer f, i;
    integer n_lt, n_ge, n_sgt, n_shift, n_signdiff;

    cmpshift dut (.A0(a[0]), .A1(a[1]), .A2(a[2]), .A3(a[3]),
                  .B0(b[0]), .B1(b[1]), .B2(b[2]), .B3(b[3]),
                  .LT(LT), .LE(LE), .SGT(SGT), .LTK(LTK), .GEK(GEK),
                  .SH0(SH0), .SH1(SH1), .SH2(SH2));

    initial begin
        $dumpfile("cmpshift.vcd");
        $dumpvars(0, cmpshift_tb);
        f = $fopen("cmpshift.truth", "w");
        $fdisplay(f, "# A0A1A2A3B0B1B2B3 LT LE SGT LTK GEK SH0 SH1 SH2");
        n_lt = 0; n_ge = 0; n_sgt = 0; n_shift = 0; n_signdiff = 0;
        for (i = 0; i < 256; i = i + 1) begin
            {b, a} = i[7:0];
            #10;
            $fdisplay(f, "%b%b%b%b%b%b%b%b %b%b%b%b%b%b%b%b",
                      a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3],
                      LT, LE, SGT, LTK, GEK, SH0, SH1, SH2);
            // Independent restatement of the expectation. Deliberately written
            // a different way from the DUT (explicit $signed compare, explicit
            // shift) so a typo in the DUT is not silently reproduced here.
            if (LT  !== (a < b))                       $fatal(1, "LT wrong");
            if (LE  !== (a <= b))                      $fatal(1, "LE wrong");
            if (SGT !== ($signed(a) > $signed(b)))     $fatal(1, "SGT wrong");
            if (LTK !== (a < 4'd10))                   $fatal(1, "LTK wrong");
            if (GEK !== (a >= 4'd3))                   $fatal(1, "GEK wrong");
            if ({SH2, SH1, SH0} !== ((a >> b[1:0]) & 3'b111))
                                                       $fatal(1, "SH wrong");
            n_lt   = n_lt   + LT;
            n_ge   = n_ge   + GEK;
            n_sgt  = n_sgt  + SGT;
            n_shift = n_shift + (b[1:0] != 0);
            n_signdiff = n_signdiff + ((a > b) !== SGT);
        end
        $fclose(f);
        // A table whose informative columns never move guards nothing. The
        // SIGNED one matters most: with only small positive operands, a signed
        // compare and an unsigned one agree, and the bug this design exists to
        // catch would be invisible.
        if (n_lt == 0 || n_lt == 256)   $fatal(1, "LT never changes");
        if (n_ge == 0 || n_ge == 256)   $fatal(1, "GEK never changes");
        if (n_sgt == 0 || n_sgt == 256) $fatal(1, "SGT never changes");
        if (n_shift == 0)               $fatal(1, "the shift amount is always 0");
        // And the signed and unsigned compares must DISAGREE somewhere, or the
        // sign-bit bias is untested by this table.
        if (n_signdiff == 0)
            $fatal(1, "signed and unsigned agree on every row - bias untested");
        $display("PASS - 256 rows; LT %0d, GEK %0d, SGT %0d, shifted %0d, signed!=unsigned %0d",
                 n_lt, n_ge, n_sgt, n_shift, n_signdiff);
        $finish;
    end
endmodule
