// loopback_tb - sweeps all 16 input combinations and writes build/loopback.truth,
// which `make test` plays at the part.
//
// The expected values come from the RTL, never from a fuse map or a decode of
// the fitted netlist - a decoder that shares code with the thing under test
// cannot fail independently of it.

`timescale 1ns/1ps

module loopback_tb;

    reg  A, B, C, D;
    wire Y0, Y1, Y2, Y3;
    integer f, i, stuck;
    reg [3:0] obs [0:15];
    reg [3:0] seen0, seen1;

    loopback dut (
        .A(A), .B(B), .C(C), .D(D),
        .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3)
    );

    initial begin
        $dumpfile("loopback.vcd");
        $dumpvars(0, loopback_tb);

        f = $fopen("loopback.truth", "w");
        $fdisplay(f, "# ABCD YYYY   (inputs A,B,C,D  outputs Y0,Y1,Y2,Y3)");

        $display("");
        $display("  A B C D | Y0 Y1 Y2 Y3");
        $display("  --------+------------");

        for (i = 0; i < 16; i = i + 1) begin
            {A, B, C, D} = i[3:0];
            #10;
            obs[i] = {Y0, Y1, Y2, Y3};
            $fdisplay(f, "%b%b%b%b %b%b%b%b", A, B, C, D, Y0, Y1, Y2, Y3);
            $display("  %b %b %b %b |  %b  %b  %b  %b", A, B, C, D, Y0, Y1, Y2, Y3);
        end

        $fclose(f);

        // ---- the table must actually constrain something -----------------------
        // Without this, an all-zero table -- every output stuck, every pin
        // swappable -- would be emitted and then pass on silicon.
        seen0 = 0; seen1 = 0;
        for (i = 0; i < 16; i = i + 1) begin
            seen1 = seen1 |  obs[i];
            seen0 = seen0 | ~obs[i];
        end
        stuck = 0;
        for (i = 0; i < 4; i = i + 1) if (!(seen0[i] && seen1[i])) stuck = stuck + 1;
        if (stuck != 0) begin
            $display("FAIL - %0d output column(s) never change: 0-seen %b, 1-seen %b",
                     stuck, seen0, seen1);
            $fatal(1);
        end

        // Pairwise distinguishable, so a swapped output pin cannot pass by luck.
        for (i = 0; i < 4; i = i + 1) begin : pairs
            integer other, differs, k;
            for (other = i + 1; other < 4; other = other + 1) begin
                differs = 0;
                for (k = 0; k < 16; k = k + 1)
                    if (obs[k][3-i] !== obs[k][3-other]) differs = differs + 1;
                if (differs == 0) begin
                    $display("FAIL - Y%0d and Y%0d are identical on all 16 rows; swapping",
                             i, other);
                    $display("       those two pins would pass.");
                    $fatal(1);
                end
            end
        end

        $display("");
        $display("PASS - 16 rows, all 4 outputs move, all six output pairs distinguishable");
        $finish;
    end

endmodule
