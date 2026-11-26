// burdrive_tb - sweeps all 16 input combinations and writes the golden truth
// table to build/burdrive.truth, which `make test` plays at the part. Expectations come from the RTL, never from the fuse map.

`timescale 1ns/1ps
module burdrive_tb;
    reg A, B, C, D;
    wire Y0, Y1, Y2, Y3, Y4, Y5;
    integer f, i, n01, n10;

    burdrive dut (.A(A), .B(B), .C(C), .D(D),
                  .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3), .Y4(Y4), .Y5(Y5));

    initial begin
        $dumpfile("burdrive.vcd");
        $dumpvars(0, burdrive_tb);
        f = $fopen("burdrive.truth", "w");
        $fdisplay(f, "# ABCD YYYYYY");
        n01 = 0; n10 = 0;
        for (i = 0; i < 16; i = i + 1) begin
            {A, B, C, D} = i[3:0];
            #10;
            $fdisplay(f, "%b%b%b%b %b%b%b%b%b%b", A, B, C, D, Y0, Y1, Y2, Y3, Y4, Y5);
            if ({Y0,Y1,Y2,Y3,Y4,Y5} === 6'b010101) n01 = n01 + 1;
            else if ({Y0,Y1,Y2,Y3,Y4,Y5} === 6'b101010) n10 = n10 + 1;
            else begin
                $display("FAIL row %b%b%b%b gave %b%b%b%b%b%b - only 010101/101010 possible",
                         A,B,C,D,Y0,Y1,Y2,Y3,Y4,Y5);
                $fatal(1);
            end
        end
        $fclose(f);
        // The test is worthless if either pattern never occurs, or if only
        // it occurs - both values must appear or there is nothing to contrast.
        if (n01 == 0 || n10 == 0) begin
            $display("FAIL - 010101 x%0d, 101010 x%0d; need both", n01, n10);
            $fatal(1);
        end
        $display("PASS - 16 rows: 010101 x%0d (suspect pattern), 101010 x%0d", n01, n10);
        $finish;
    end
endmodule
