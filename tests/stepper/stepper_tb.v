// stepper_tb - golden TRACE for stepper, written to build/stepper.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: one row per applied vector, `<CLK><RSTn> <Q0..Q7><F0..F3>`, the columns
// named by the ORDER of the rows in stepper.pins.
//
// THE CLOCK IS A LEVEL COLUMN, NOT A PULSE. A clock EDGE is the transition
// between two adjacent rows, so one cycle is TWO rows -- CLK=0 then CLK=1 -- and
// BOTH are sampled. minipro's own `C` token pulses a pin, which contains both
// edges and so cannot tell a posedge design from a negedge one.
//
// SAMPLE BOTH PHASES. Sampled only after the falling edge, a posedge counter
// and a NEGEDGE counter hold the same value -- both have incremented -- so a
// fall-sampled trace cannot tell them apart. The check at the bottom measures
// exactly this: divergence from a negedge reference, split by clock phase.
// Every diverging row is a CLK=1 row.
//
// CLOSED LOOP. minipro replays the whole list at least twice inside one
// powered transaction, so state carries between passes. This trace begins AND
// ends with RSTn asserted at CLK=0, and the two passes are required to agree.
//
// RSTn never moves in the same transition as the clock: it is asserted and
// released while CLK is low, so the async clear is never racing an edge.
//
// The async clear is DEMONSTRATED, not assumed: it is asserted once while the
// counter holds a non-zero value, which a design that ignored RSTn would fail.

`timescale 1ns/1ps

module stepper_tb;

    localparam STEPS  = 256;                 // every value, every flag
    localparam PRE    = 5;                   // cycles before the clear demo
    localparam NROWS  = 2 + 2*PRE + 2 + 2*STEPS + 1;

    reg  CLK, RSTn;
    wire Q0, Q1, Q2, Q3, Q4, Q5, Q6, Q7, F0, F1, F2, F3;

    reg  [1:0]  stim [0:NROWS-1];            // {CLK, RSTn}
    reg  [11:0] obs1 [0:NROWS-1];
    reg  [11:0] obs2 [0:NROWS-1];

    integer f, i, r, pass;
    integer seen, clr_shown, div_hi, div_lo;
    reg [255:0] hit;
    reg [11:0] prev;

    stepper dut (
        .CLK(CLK), .RSTn(RSTn),
        .Q0(Q0), .Q1(Q1), .Q2(Q2), .Q3(Q3),
        .Q4(Q4), .Q5(Q5), .Q6(Q6), .Q7(Q7),
        .F0(F0), .F1(F1), .F2(F2), .F3(F3)
    );

    // THE REFERENCE THAT MAKES THE EDGE OBSERVABLE. Same counter, falling edge.
    // The trace is required to diverge from it, so a trace that cannot tell the
    // two apart fails here instead of passing on the part.
    reg [7:0] refcnt;
    always @(negedge CLK or negedge RSTn)
        if (!RSTn) refcnt <= 8'h00; else refcnt <= refcnt + 8'h01;

    initial begin
        $dumpfile("stepper.vcd");
        $dumpvars(0, stepper_tb);

        // ---- build the stimulus ---------------------------------------------
        r = 0;
        stim[r] = 2'b00; r = r + 1;                 // CLK=0, RSTn=0  <- loop close
        stim[r] = 2'b01; r = r + 1;                 // release, counter at 0
        for (i = 0; i < PRE; i = i + 1) begin
            stim[r]   = 2'b11;                      // rising edge
            stim[r+1] = 2'b01;                      // falling edge
            r = r + 2;
        end
        stim[r] = 2'b00; r = r + 1;                 // ASYNC CLEAR with cnt != 0
        stim[r] = 2'b01; r = r + 1;                 // release
        for (i = 0; i < STEPS; i = i + 1) begin
            stim[r]   = 2'b11;
            stim[r+1] = 2'b01;
            r = r + 2;
        end
        stim[r] = 2'b00; r = r + 1;                 // close the loop
        if (r != NROWS) begin
            $display("FAIL - built %0d rows, NROWS says %0d", r, NROWS);
            $fatal(1);
        end

        // ---- apply it twice --------------------------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1) begin
            for (r = 0; r < NROWS; r = r + 1) begin
                {CLK, RSTn} = stim[r];
                #10;
                if (pass == 1) obs1[r] = {Q0,Q1,Q2,Q3,Q4,Q5,Q6,Q7,F0,F1,F2,F3};
                else           obs2[r] = {Q0,Q1,Q2,Q3,Q4,Q5,Q6,Q7,F0,F1,F2,F3};
            end
        end

        // ---- the loop must be closed ------------------------------------------
        for (r = 0; r < NROWS; r = r + 1) begin
            if (obs1[r] !== obs2[r]) begin
                $display("FAIL - the trace is NOT a closed loop: row %0d reads %b in pass 1, %b in pass 2.",
                         r, obs1[r], obs2[r]);
                $fatal(1);
            end
            if (^obs1[r] === 1'bx) begin
                $display("FAIL - row %0d is undefined", r);
                $fatal(1);
            end
        end

        // ---- write the trace ---------------------------------------------------
        f = $fopen("stepper.truth", "w");
        $fdisplay(f, "# CLK,RSTn  Q0..Q7,F0..F3   -- ORDERED TRACE, needs --sequential");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b%b %b", stim[r][1], stim[r][0], obs1[r]);
        $fclose(f);

        // ---- coverage: every counter value, and the clear actually cleared -------
        hit = 256'b0; clr_shown = 0; prev = 12'bx;
        for (r = 0; r < NROWS; r = r + 1) begin
            hit[obs1[r][11:4]] = 1'b1;
            // a conclusive clear: RSTn asserted on this row, and the row before
            // held a non-zero count, so a design ignoring RSTn reads differently
            if (stim[r][0] === 1'b0 && r > 0 && prev[11:4] !== 8'h00
                && obs1[r][11:4] === 8'h00) clr_shown = clr_shown + 1;
            prev = obs1[r];
        end
        seen = 0;
        for (i = 0; i < 256; i = i + 1) if (hit[i]) seen = seen + 1;
        if (seen != 256) begin
            $display("FAIL - only %0d of 256 counter values appear in the trace", seen);
            $fatal(1);
        end
        if (clr_shown == 0) begin
            $display("FAIL - the async clear is never shown clearing a non-zero count");
            $fatal(1);
        end

        // ---- ...and the EDGE must be observable ---------------------------------
        div_hi = 0; div_lo = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            {CLK, RSTn} = stim[r];
            #10;
            // Q0 is cnt[0], so the numeric order is Q7..Q0. Comparing
            // {Q0..Q7} instead compares a BIT-REVERSED counter, which diverges
            // from the reference almost everywhere and would make this check
            // pass for the wrong reason.
            if ({Q7,Q6,Q5,Q4,Q3,Q2,Q1,Q0} !== refcnt) begin
                if (stim[r][1]) div_hi = div_hi + 1; else div_lo = div_lo + 1;
            end
        end
        if (div_hi == 0) begin
            $display("FAIL - the trace cannot tell a posedge counter from a negedge one.");
            $display("       Sample the CLK=1 rows, not only the settled CLK=0 ones.");
            $fatal(1);
        end

        $display("PASS - %0d rows, closed loop proved over 2 passes, all 256 values, %0d conclusive clear(s), diverges from a negedge counter on %0d CLK=1 rows and %0d CLK=0 rows",
                 NROWS, clr_shown, div_hi, div_lo);
        $finish;
    end

endmodule
