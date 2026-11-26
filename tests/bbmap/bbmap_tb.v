// bbmap_tb - the wiring control's testbench (width 6; see bbmap.v).
//
// Sweeps every input combination and writes build/bbmap.truth, which `make test`
// plays at the part in the TL866 socket. Expectations come from the RTL, never from a
// fuse map - a decoder sharing code with the thing under test cannot fail
// independently of it.
//
// The assertions are the point: a control that cannot fail is not a control,
// so this refuses to emit a table that would let a dead, stuck or swapped pin
// pass.

`timescale 1ns/1ps

module bbmap_tb;

    localparam N = 6;
    reg  [N-1:0] I;
    wire Y0, Y1, Y2, Y3, Y4, Y5;
    integer f, i, j, k, stuck, differs, dead;
    reg [N-1:0] obs [0:(1<<N)-1];
    reg [N-1:0] seen0, seen1, sig [0:N-1];

    bbmap dut (.I0(I[0]), .I1(I[1]), .I2(I[2]), .I3(I[3]), .I4(I[4]), .I5(I[5]), .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3), .Y4(Y4), .Y5(Y5));

    initial begin
        $dumpfile("bbmap.vcd");
        $dumpvars(0, bbmap_tb);
        f = $fopen("bbmap.truth", "w");
        $fdisplay(f, "# I0..I%0d Y0..Y%0d  (walking 1 identifies every wire)",
                  N-1, N-1);
        for (i = 0; i < (1<<N); i = i + 1) begin
            I = i[N-1:0];
            #10;
            obs[i] = {Y5, Y4, Y3, Y2, Y1, Y0};
            $fdisplay(f, "%b%b%b%b%b%b %b%b%b%b%b%b", I[0], I[1], I[2], I[3], I[4], I[5], Y0, Y1, Y2, Y3, Y4, Y5);
        end
        $fclose(f);

        seen0 = 0; seen1 = 0;
        for (i = 0; i < (1<<N); i = i + 1) begin
            seen1 = seen1 |  obs[i];
            seen0 = seen0 | ~obs[i];
        end
        stuck = 0;
        for (i = 0; i < N; i = i + 1)
            if (!(seen0[i] && seen1[i])) stuck = stuck + 1;
        if (stuck != 0) begin
            $display("FAIL - %0d output column(s) never change", stuck);
            $fatal(1);
        end

        for (i = 0; i < N; i = i + 1)
            for (j = i + 1; j < N; j = j + 1) begin
                differs = 0;
                for (k = 0; k < (1<<N); k = k + 1)
                    if (obs[k][i] !== obs[k][j]) differs = differs + 1;
                if (differs == 0) begin
                    $display("FAIL - Y%0d and Y%0d identical on every row;", i, j);
                    $display("       swapping those two pins would pass.");
                    $fatal(1);
                end
            end

        dead = 0;
        for (i = 0; i < N; i = i + 1) begin
            sig[i] = obs[1 << i] ^ obs[0];
            if (sig[i] == 0) begin
                $display("FAIL - I%0d changes no output", i);
                dead = dead + 1;
            end
        end
        if (dead != 0) $fatal(1);
        for (i = 0; i < N; i = i + 1)
            for (j = i + 1; j < N; j = j + 1)
                if (sig[i] === sig[j]) begin
                    $display("FAIL - I%0d and I%0d share signature %b", i, j, sig[i]);
                    $fatal(1);
                end

        $display("");
        $display("PASS - %0d rows, %0d outputs all move, pairs distinguishable,",
                 1<<N, N);
        $display("       %0d inputs live with unique signatures", N);
        $finish;
    end

endmodule
