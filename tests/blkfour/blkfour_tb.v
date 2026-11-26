// blkfour_tb - sweeps all 64 input combinations and writes build/blkfour.truth,
// which `make test` plays at the part. Expectations come from the RTL, never
// from the fuse map.

`timescale 1ns/1ps
module blkfour_tb;
    reg A, B, C, D, E, F;
    wire Y0, Y1, Y2, Y3, Y5;
    integer f, i, informative;

    blkfour dut (.A(A), .B(B), .C(C), .D(D), .E(E), .F(F),
              .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3), .Y5(Y5));

    initial begin
        $dumpfile("blkfour.vcd");
        $dumpvars(0, blkfour_tb);
        f = $fopen("blkfour.truth", "w");
        $fdisplay(f, "# ABCDEF YYYYY");
        informative = 0;
        for (i = 0; i < 64; i = i + 1) begin
            {A,B,C,D,E,F} = i[5:0];
            #10;
            $fdisplay(f, "%b%b%b%b%b%b %b%b%b%b%b", A,B,C,D,E,F, Y0,Y1,Y2,Y3,Y5);
            if ({Y0,Y1,Y2,Y3,Y5} !== 5'b00000) informative = informative + 1;
        end
        $fclose(f);
        if (informative == 0) begin
            $display("FAIL - every row is all-zero; the table guards nothing");
            $fatal(1);
        end
        $display("PASS - 64 rows, %0d with a non-zero expectation", informative);
        $finish;
    end
endmodule
