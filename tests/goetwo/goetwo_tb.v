// goetwo_tb - golden table for goetwo, written to build/goetwo.truth for
// `synth/atf15xx/logicic.py`.
//
// FORMAT: `<A><B><C><D><E> <Y0><Y1><Y2><Y3>`, columns in goetwo.pins row
// order. Combinational -- all 32 input combinations, no `--sequential`.
//
// Checked against an independent statement of the design. And the table must
// be able to tell TWO nets from one: it has to contain rows where one group is
// driven while the other floats, in both directions. A table without them
// would pass just as well if both groups shared one enable.

`timescale 1ns/1ps

module goetwo_tb;

    reg  A, B, C, D, E;
    wire Y0, Y1, Y2, Y3;
    integer f, i, bad, only1, only2, none;
    reg [1:0] w1, w2;

    goetwo dut (
        .A(A), .B(B), .C(C), .D(D), .E(E),
        .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3)
    );

    initial begin
        $dumpfile("goetwo.vcd");
        $dumpvars(0, goetwo_tb);

        f = $fopen("goetwo.truth", "w");
        $fdisplay(f, "# A,B,C,D,E  Y0,Y1,Y2,Y3   (z = high-Z, a real Z expectation)");

        bad = 0; only1 = 0; only2 = 0; none = 0;
        for (i = 0; i < 32; i = i + 1) begin
            {A, B, C, D, E} = i[4:0];
            #10;
            $fdisplay(f, "%b%b%b%b%b %b%b%b%b", A, B, C, D, E, Y0, Y1, Y2, Y3);
            w1 = (A | B) ? {E, A ^ E}  : 2'bzz;
            w2 = (C | D) ? {~E, C & E} : 2'bzz;
            if ({Y0, Y1, Y2, Y3} !== {w1, w2}) begin
                $display("FAIL - %b%b%b%b%b reads %b, want %b",
                         A, B, C, D, E, {Y0, Y1, Y2, Y3}, {w1, w2});
                bad = bad + 1;
            end
            if ((A | B) && !(C | D)) only1 = only1 + 1;
            if (!(A | B) && (C | D)) only2 = only2 + 1;
            if (!(A | B) && !(C | D)) none = none + 1;
        end
        $fclose(f);

        if (bad != 0 || only1 == 0 || only2 == 0 || none == 0) begin
            $display("FAIL - %0d wrong rows; %0d rows only group 1 driven, %0d only group 2, %0d none",
                     bad, only1, only2, none);
            $fatal(1);
        end
        $display("PASS - 32 rows: %0d only group 1 driven, %0d only group 2, %0d all high-Z -> build/goetwo.truth",
                 only1, only2, none);
        $finish;
    end

endmodule
