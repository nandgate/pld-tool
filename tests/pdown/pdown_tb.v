// pdown_tb - the golden TRACE, written to build/pdown.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: `<a><PD> <y>`, columns named by the ORDER of the rows in pdown.pins.
//
// The freeze needs PD1 to move BETWEEN rows -- alive, freeze, change the input,
// the output must not follow, thaw, it must follow -- and a column exists only
// where a `.pins` row does. With `set pd1 on` the pad is reserved to the fitter
// yet driven by the tester, and the `test` role says exactly that: a vector
// column, never a placement.
//
// THE FREEZE MODEL COMES FROM `pdown.pins`, NOT FROM THE RTL. `pdown.v` is
// `y = a` and cannot express power-down -- `set pd1 on` is a DEVICE OPTION. The
// two marked lines below turn its documented meaning ("asserting it latches /
// freezes all device state") into the expectation. Same rule as `opencol` in
// odrain and `set keeper on` in keeper: for a pin attribute or a device option
// the expectation comes from the declared attribute, which is still the design's
// own specification in the file the fitter reads. It is not a decode of the
// fitted netlist, which is the thing the rule forbids.
//
// WHAT "FROZEN" MEANS ELECTRICALLY IS NOT ASSUMED. A powered-down output
// could be actively held or released to high-Z. This trace expects the HELD
// LEVEL; if the part releases instead, the row reads `Z` and fails -- which is a
// real result about the silicon, not a broken test.
//
// THE ROWS THAT CARRY THE RESULT are the two where PD is asserted and `a`
// disagrees with `y`. Nothing but a frozen part reads that way: a dead part, a
// stuck pad or a part that ignored PD1 all read differently on one of them.
//
// CLOSED LOOP: the last row returns to row 0's condition -- PD low, a low, y
// low -- because minipro replays the whole list.

`timescale 1ns/1ps

module pdown_tb;

    localparam NROWS = 9;

    reg  a, pd;
    wire y;
    integer f, r, conclusive, alive;
    reg [1:0] stim [0:NROWS-1];         // {a, PD}
    reg       obs  [0:NROWS-1];
    reg       frozen;

    pdown dut (.a(a), .y(y));

    initial begin
        $dumpfile("pdown.vcd");
        $dumpvars(0, pdown_tb);

        //            a  PD    what the part does
        stim[0] = 2'b00;   //  awake, y follows a  <- the loop closes here
        stim[1] = 2'b10;   //  awake, y = 1
        stim[2] = 2'b11;   //  FREEZE while y = 1
        stim[3] = 2'b01;   //  frozen, a drops -- y must NOT follow   <- result
        stim[4] = 2'b00;   //  thaw; y follows the input given while asleep
        stim[5] = 2'b01;   //  FREEZE while y = 0
        stim[6] = 2'b11;   //  frozen, a rises -- y must NOT follow   <- result
        stim[7] = 2'b10;   //  thaw
        stim[8] = 2'b00;   //  back to row 0's condition

        frozen = 1'bx;
        for (r = 0; r < NROWS; r = r + 1) begin
            {a, pd} = stim[r];
            #10;
            if (!pd) begin
                if (y !== a) begin
                    $display("FAIL - row %0d is awake but y=%b does not follow a=%b",
                             r, y, a);
                    $fatal(1);
                end
                frozen = y;             // what the part would latch if PD1 rose now
                obs[r] = y;
            end else begin
                obs[r] = frozen;        // `set pd1 on`: state is latched, output held
            end
        end

        f = $fopen("pdown.truth", "w");
        $fdisplay(f, "# a,PD  y   -- ORDERED TRACE; PD is a `test` column, not a placement");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b%b %b", stim[r][1], stim[r][0], obs[r]);
        $fclose(f);

        // ---- the result rows: frozen, with the input disagreeing ---------------
        conclusive = 0;
        for (r = 0; r < NROWS; r = r + 1)
            if (stim[r][0] === 1'b1 && obs[r] !== stim[r][1]) conclusive = conclusive + 1;
        if (conclusive < 2) begin
            $display("FAIL - only %0d row(s) hold the output against a changed input.",
                     conclusive);
            $display("       Fewer than two and a pad stuck at one level would pass.");
            $fatal(1);
        end

        // ---- the part must be shown ALIVE on both sides of each freeze ----------
        // Without this the trace cannot tell a frozen part from a dead one.
        alive = 0;
        for (r = 1; r < NROWS; r = r + 1)
            if (stim[r][0] === 1'b0 && stim[r-1][0] === 1'b1
                && obs[r] === stim[r][1] && obs[r] !== obs[r-1]) alive = alive + 1;
        if (alive < 2) begin
            $display("FAIL - only %0d thaw(s) show the output resuming; a dead part",
                     alive);
            $display("       would produce the same held reading as a frozen one.");
            $fatal(1);
        end

        // ---- closed loop --------------------------------------------------------
        if (stim[NROWS-1] !== stim[0] || obs[NROWS-1] !== obs[0]) begin
            $display("FAIL - the trace does not return to row 0's condition");
            $fatal(1);
        end

        $display("PASS - %0d rows, %0d conclusive frozen rows, %0d thaws show it resuming, loop closed",
                 NROWS, conclusive, alive);
        $finish;
    end

endmodule
