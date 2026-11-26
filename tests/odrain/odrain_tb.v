// odrain_tb - golden table for odrain, written to build/odrain.truth for
// `synth/atf15xx/logicic.py`.
//
// FORMAT: `<a> <y_pp><y_od>`, columns named by the ORDER of the rows in
// odrain.pins. Two rows -- the design is one input wide. Use `--repeat` for
// statistics.
//
// The difference between push-pull and open-drain is output IMPEDANCE at logic
// 1: push-pull drives high, open-drain lets go. A read through a pull-up alone
// cannot tell those apart -- both read 1 -- but minipro plays every vector
// twice, once pulled up and once pulled down, so a released pad has a signature
// of its own: `Z`.
//
// THE PAD MODEL COMES FROM `odrain.pins`, NOT FROM THE RTL AND NOT FROM A
// FUSE MAP. `opencol` is a PIN ATTRIBUTE -- the RTL says `y_od = a` and cannot
// say anything about drive strength, so the one line below turns the attribute's
// documented meaning ("drives low or hi-Z, never drives high") into the
// expectation. That is the design's own specification, in the same file the
// fitter reads. It is emphatically not a decode of the fitted netlist: a checker
// that shared machinery with the thing under test could not fail independently
// of it.

`timescale 1ns/1ps

module odrain_tb;

    reg  a;
    wire y_pp, y_od;
    integer f, i, differ;
    reg [1:0] obs [0:1];

    odrain dut (.a(a), .y_pp(y_pp), .y_od(y_od));

    // `opencol` on y_od: drives low, or releases. Never drives high.
    wire y_od_pad = y_od ? 1'bz : 1'b0;

    initial begin
        $dumpfile("odrain.vcd");
        $dumpvars(0, odrain_tb);

        f = $fopen("odrain.truth", "w");
        $fdisplay(f, "# a  y_pp,y_od   (y_od is `opencol`: z where push-pull drives high)");
        for (i = 0; i < 2; i = i + 1) begin
            a = i[0];
            #10;
            obs[i] = {y_pp, y_od_pad};
            $fdisplay(f, "%b %b%b", a, y_pp, y_od_pad);
        end
        $fclose(f);

        // ---- the two outputs must DIFFER, or the test compares nothing ----------
        // Same function, same part, one fuse apart: if the table is identical for
        // both columns then `opencol` is invisible to it.
        differ = 0;
        for (i = 0; i < 2; i = i + 1)
            if (obs[i][1] !== obs[i][0]) differ = differ + 1;
        if (differ == 0) begin
            $display("FAIL - y_pp and y_od have the same expectation on every row;");
            $display("       this table cannot see the `opencol` attribute at all.");
            $fatal(1);
        end

        // ---- the open-drain column must never expect a driven HIGH ---------------
        for (i = 0; i < 2; i = i + 1)
            if (obs[i][0] === 1'b1) begin
                $display("FAIL - row %0d expects y_od to DRIVE high; open-drain never does", i);
                $fatal(1);
            end

        // ---- ...and the push-pull control must, or there is no contrast -----------
        if (obs[0][1] !== 1'b0 || obs[1][1] !== 1'b1) begin
            $display("FAIL - y_pp is not a clean push-pull control: %b then %b",
                     obs[0][1], obs[1][1]);
            $fatal(1);
        end

        $display("PASS - 2 rows, y_od expects L then Z where y_pp expects L then H (%0d row differs)",
                 differ);
        $finish;
    end

endmodule
