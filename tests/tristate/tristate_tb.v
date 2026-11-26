// tristate_tb - golden table for tristate, written to build/tristate.truth for
// `synth/atf15xx/logicic.py`.
//
// FORMAT: `<OE><A><B> <Y0><Y1><Y2><Y3>`, columns named by the ORDER of the rows
// in tristate.pins. Combinational -- one row per input combination, order
// irrelevant, no `--sequential` and no closed loop to worry about.
//
// THE HIGH-Z ROWS ARE `z`, AND ON THE SOCKET THAT IS A REAL EXPECTATION.
// minipro plays the whole list twice, once with a weak pull-up on the socket and
// once with a pull-down; a driven pin must read the same both ways and a
// released one must not. So every OE=0 row is conclusive on its own, for every
// output, whatever the enabled value was.

`timescale 1ns/1ps

module tristate_tb;

    reg  OE, A, B;
    wire Y0, Y1, Y2, Y3;
    integer f, i, floated, pair;
    reg [3:0] obs [0:7];
    reg [2:0] stim [0:7];

    tristate dut (
        .OE(OE), .A(A), .B(B),
        .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3)
    );

    initial begin
        $dumpfile("tristate.vcd");
        $dumpvars(0, tristate_tb);

        f = $fopen("tristate.truth", "w");
        $fdisplay(f, "# OE,A,B  Y0,Y1,Y2,Y3   (z = high-Z, a real Z expectation)");

        // For each (A,B) the enabled row comes first, then the disabled row.
        for (i = 0; i < 8; i = i + 1) begin
            {A, B} = i[2:1];
            OE     = ~i[0];
            #10;
            stim[i] = {OE, A, B};
            obs[i]  = {Y0, Y1, Y2, Y3};
            $fdisplay(f, "%b%b%b %b%b%b%b", OE, A, B, Y0, Y1, Y2, Y3);
        end
        $fclose(f);

        // ---- every disabled row must actually float --------------------------
        floated = 0;
        for (i = 0; i < 8; i = i + 1)
            if (stim[i][2] === 1'b0) begin
                if (obs[i] !== 4'bzzzz) begin
                    $display("FAIL - row %0d has OE=0 but reads %b, not zzzz", i, obs[i]);
                    $fatal(1);
                end
                floated = floated + 1;
            end
        if (floated != 4) begin
            $display("FAIL - expected 4 disabled rows, counted %0d", floated);
            $fatal(1);
        end

        // ---- the four outputs must be pairwise distinguishable ----------------
        // Otherwise a swapped output pin passes by luck. Y0=A, Y1=B, Y2=A&B,
        // Y3=A|B differ pairwise somewhere in the enabled rows -- check it rather
        // than assume it.
        for (pair = 0; pair < 4; pair = pair + 1) begin : outer
            integer other, differs;
            for (other = pair + 1; other < 4; other = other + 1) begin
                differs = 0;
                for (i = 0; i < 8; i = i + 1)
                    if (stim[i][2] === 1'b1 && obs[i][3-pair] !== obs[i][3-other])
                        differs = differs + 1;
                if (differs == 0) begin
                    $display("FAIL - Y%0d and Y%0d are identical on every enabled row;",
                             pair, other);
                    $display("       swapping those two pins would pass.");
                    $fatal(1);
                end
            end
        end

        $display("PASS - 8 rows, 4 conclusive high-Z rows (16 released pins), all six output pairs distinguishable");
        $finish;
    end

endmodule
