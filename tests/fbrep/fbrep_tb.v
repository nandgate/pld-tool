// fbrep_tb - golden table for fbrep, written to build/fbrep.truth for
// `synth/atf15xx/logicic.py`.
//
// FORMAT: `<a><b><c><d> <y1><y2><y3>`, columns named by the ORDER of the rows in
// fbrep.pins. Combinational, all 16 input combinations, order irrelevant.
//
// What is under test is the REPLICATION fuse recipe: `F = ~(a & b)` is published
// as a column in each reading block, one copy per block. That is a property of
// the fit, not of the table -- the table's job is to be sensitive to the
// function of every reader, so a copy that does not reach its reader shows up.
// The cover itself is specified in synth/atf-fit/designs/fbrep/fbrep.py.

`timescale 1ns/1ps

module fbrep_tb;

    reg  a, b, c, d;
    wire y1, y2, y3;
    integer f, i, k, other, differs, stuck, fboth;
    reg [2:0] obs [0:15];
    reg [2:0] seen0, seen1;

    fbrep dut (.a(a), .b(b), .c(c), .d(d), .y1(y1), .y2(y2), .y3(y3));

    initial begin
        $dumpfile("fbrep.vcd");
        $dumpvars(0, fbrep_tb);

        f = $fopen("fbrep.truth", "w");
        $fdisplay(f, "# a,b,c,d  y1,y2,y3");
        for (i = 0; i < 16; i = i + 1) begin
            {a, b, c, d} = i[3:0];
            #10;
            obs[i] = {y1, y2, y3};
            $fdisplay(f, "%b%b%b%b %b%b%b", a, b, c, d, y1, y2, y3);
        end
        $fclose(f);

        // ---- every output must move -------------------------------------------
        seen0 = 0; seen1 = 0;
        for (i = 0; i < 16; i = i + 1) begin
            seen1 = seen1 |  obs[i];
            seen0 = seen0 | ~obs[i];
        end
        stuck = 0;
        for (i = 0; i < 3; i = i + 1) if (!(seen0[i] && seen1[i])) stuck = stuck + 1;
        if (stuck != 0) begin
            $display("FAIL - %0d output column(s) never change: 0-seen %b, 1-seen %b",
                     stuck, seen0, seen1);
            $fatal(1);
        end

        // ---- the published cube must be exercised BOTH ways ---------------------
        // F = ~(a & b). If the table only ever visited F=1 a reader wired to a
        // constant would pass, and replication would be untested.
        fboth = 0;
        for (i = 0; i < 16; i = i + 1)
            if (i[3] && i[2]) fboth = fboth + 1;      // a & b, i.e. F = 0
        if (fboth == 0 || fboth == 16) begin
            $display("FAIL - the published cube F is constant across the table");
            $fatal(1);
        end

        // ---- the three readers must be pairwise distinguishable ------------------
        // Each copy of F serves a different reader in a different block; if two
        // readers had the same table a swapped output pin would pass.
        for (i = 0; i < 3; i = i + 1)
            for (other = i + 1; other < 3; other = other + 1) begin
                differs = 0;
                for (k = 0; k < 16; k = k + 1)
                    if (obs[k][2-i] !== obs[k][2-other]) differs = differs + 1;
                if (differs == 0) begin
                    $display("FAIL - y%0d and y%0d are identical on all 16 rows", i+1, other+1);
                    $fatal(1);
                end
            end

        $display("PASS - 16 rows, all 3 readers move, F exercised both ways (%0d rows with F=0), all three reader pairs distinguishable",
                 fboth);
        $finish;
    end

endmodule
