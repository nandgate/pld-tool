// goefb_tb - writes build/goefb.truth for `make test`: the UNPATCHED fit, whose
// four pads are enabled by the OE pin as the RTL says. Columns follow
// goefb.pins: <OE,A,B> <EN,Y0,Y1,Y2,Y3>; a disabled pad is `z`, a real hi-Z
// expectation in the socket test.
//
// The probe this design is named for -- the same fit with GOE1 driven from EN's
// macrocell -- is not described by this RTL; goefb_build.py and goefb_vectors.py
// make and test that bitstream.

`timescale 1ns/1ps

module goefb_tb;

    reg  OE, A, B;
    wire EN, Y0, Y1, Y2, Y3;
    integer f, i, n;
    reg [4:0] seen0, seen1, seenz;
    reg [2:0] stim [0:7];
    reg [4:0] obs  [0:7];

    goefb dut (
        .OE(OE), .A(A), .B(B),
        .EN(EN), .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3)
    );

    task row;
        begin
            #10;
            if (^{OE, A, B, EN} === 1'bx || {Y0, Y1, Y2, Y3} !== {4{1'bz}} && ^{Y0, Y1, Y2, Y3} === 1'bx)
                $fatal(1, "row OE=%b A=%b B=%b reads x: %b %b%b%b%b", OE, A, B, EN, Y0, Y1, Y2, Y3);
            stim[n] = {OE, A, B};
            obs[n]  = {EN, Y0, Y1, Y2, Y3};
            n = n + 1;
            seen0 = seen0 | ~{EN, Y0, Y1, Y2, Y3};
            seen1 = seen1 |  {EN, Y0, Y1, Y2, Y3};
            seenz = seenz | {1'b0, Y0 === 1'bz, Y1 === 1'bz, Y2 === 1'bz, Y3 === 1'bz};
        end
    endtask

    initial begin
        $dumpfile("goefb.vcd");
        $dumpvars(0, goefb_tb);

        seen0 = 0; seen1 = 0; seenz = 0; n = 0;
        for (i = 0; i < 4; i = i + 1) begin
            {A, B} = i[1:0];
            OE = 1'b1; row();     // enabled  - outputs drive
            OE = 1'b0; row();     // disabled - outputs must float
        end

        // Every column must be seen at 0 and at 1, and every pad released --
        // checked BEFORE the table is written, so a failing run leaves none.
        if ((seen0 & seen1) !== 5'b11111 || seenz !== 5'b01111)
            $fatal(1, "a column never changes: 0 %b, 1 %b, z %b", seen0, seen1, seenz);

        f = $fopen("goefb.truth", "w");
        $fdisplay(f, "# OE A B  EN Y0 Y1 Y2 Y3   (z = high-Z)");
        for (i = 0; i < n; i = i + 1)
            $fdisplay(f, "%b %b", stim[i], obs[i]);
        $fclose(f);
        $display("PASS - 8 rows -> build/goefb.truth; every output seen 0 and 1, every pad released");
        $finish;
    end

endmodule
