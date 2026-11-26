// sharecnt_tb - the golden TRACE, written to build/sharecnt.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: one row per applied vector, `<CLK,RSTn,START,SEL0,SEL1> <T0,T1,T2,T3,Z0,Z1,Z2,Z3>`, columns named by
// the ORDER of the rows in sharecnt.pins.
//
// THE CLOCK IS A LEVEL COLUMN, NOT A PULSE. An edge is the transition between
// two adjacent rows. Each step is THREE rows:
//
//   a  CLK=0, this step's inputs applied   -> setup, clock low
//   b  CLK=1                               -> the RISING edge
//   c  CLK=0                               -> the falling edge
//
// so no input ever moves in the same transition as a clock edge, in either
// direction. That matters beyond setup/hold: a design with a product-term clock
// can MAKE an edge out of an input change, and a two-row step would hide it.
//
// SAMPLE BOTH PHASES. Read only after the falling edge, this design and the
// same design clocked on the OPPOSITE EDGE hold the same value, so such a trace
// cannot tell them apart. The check at the bottom measures that, split by
// clock phase.
//
// CLOSED LOOP. minipro replays the whole list at least twice inside one
// powered transaction, so state carries between passes. This trace begins and
// ends on the same row -- reset asserted, clock low, every other input 0 -- and
// the two passes are required to agree row for row.

`timescale 1ns/1ps

module sharecnt_tb;

    localparam STEPS = 320;
    localparam NROWS = 2 + 3*STEPS + 1;

    reg CLK, RSTn, START, SEL0, SEL1;
    wire T0, T1, T2, T3, Z0, Z1, Z2, Z3;
    wire r_T0, r_T1, r_T2, r_T3, r_Z0, r_Z1, r_Z2, r_Z3;

    reg [4:0] stim [0:NROWS-1];          // {CLK, RSTn, START, SEL0, SEL1}
    reg [7:0] obs1 [0:NROWS-1];
    reg [7:0] obs2 [0:NROWS-1];

    integer f, i, r, pass, pass_ok;
    integer div_hi, div_lo, stuck;
    reg [7:0] seen0, seen1;

    sharecnt dut (.CLK(CLK), .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1), .T0(T0), .T1(T1), .T2(T2), .T3(T3), .Z0(Z0), .Z1(Z1), .Z2(Z2), .Z3(Z3));

    // THE REFERENCE THAT MAKES THE EDGE OBSERVABLE: the same design clocked on
    // the opposite edge. The trace must diverge from it, so a trace that cannot
    // see edge polarity fails here rather than passing on the part.
    sharecnt refdut (.CLK(~CLK), .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1), .T0(r_T0), .T1(r_T1), .T2(r_T2), .T3(r_T3), .Z0(r_Z0), .Z1(r_Z1), .Z2(r_Z2), .Z3(r_Z3));

    initial begin
        $dumpfile("sharecnt.vcd");
        $dumpvars(0, sharecnt_tb);

        // ---- build the stimulus ---------------------------------------------
        r = 0;
        stim[r] = {5{1'b0}}; r = r + 1;                    // reset, clock low <- loop close
        stim[r] = {1'b0, 1'b1, 1'b0, 1'b0, 1'b0}; r = r + 1;                // release reset
        for (i = 1; i <= STEPS; i = i + 1) begin
            stim[r]   = {1'b0, 1'b1, (i >= 2), (((i / 80) % 2) == 1), (((i / 160) % 2) == 1)};         // a: inputs, clock low
            stim[r+1] = {1'b1, 1'b1, (i >= 2), (((i / 80) % 2) == 1), (((i / 160) % 2) == 1)};         // b: RISING edge
            stim[r+2] = {1'b0, 1'b1, (i >= 2), (((i / 80) % 2) == 1), (((i / 160) % 2) == 1)};         // c: falling edge
            r = r + 3;
        end
        stim[r] = {5{1'b0}}; r = r + 1;                    // close the loop
        if (r != NROWS) begin
            $display("FAIL - built %0d rows, NROWS says %0d", r, NROWS);
            $fatal(1);
        end

        // ---- apply it twice ---------------------------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1)
            for (r = 0; r < NROWS; r = r + 1) begin
                {CLK, RSTn, START, SEL0, SEL1} = stim[r];
                #10;
                if (pass == 1) obs1[r] = {T0, T1, T2, T3, Z0, Z1, Z2, Z3};
                else           obs2[r] = {T0, T1, T2, T3, Z0, Z1, Z2, Z3};
            end

        // ---- the loop must be closed -------------------------------------------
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

        // ---- write the trace ----------------------------------------------------
        f = $fopen("sharecnt.truth", "w");
        $fdisplay(f, "# CLK,RSTn,START,SEL0,SEL1  T0,T1,T2,T3,Z0,Z1,Z2,Z3   -- ORDERED TRACE, needs --sequential");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b %b", stim[r], obs1[r]);
        $fclose(f);

        // ---- every output must move ----------------------------------------------
        // A column that is constant across the whole trace tests nothing about the
        // pin it is on, and would pass with the pad stuck.
        seen0 = 0; seen1 = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            seen1 = seen1 |  obs1[r];
            seen0 = seen0 | ~obs1[r];
        end
        stuck = 0;
        for (i = 0; i <= 7; i = i + 1)
            if (!(seen0[i] && seen1[i])) stuck = stuck + 1;
        if (stuck != 0) begin
            $display("FAIL - %0d output column(s) never change: 0-seen %b, 1-seen %b",
                     stuck, seen0, seen1);
            $fatal(1);
        end

        // ---- ...and the EDGE must be observable ------------------------------------
        div_hi = 0; div_lo = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            {CLK, RSTn, START, SEL0, SEL1} = stim[r];
            #10;
            if ({T0, T1, T2, T3, Z0, Z1, Z2, Z3} !== {r_T0, r_T1, r_T2, r_T3, r_Z0, r_Z1, r_Z2, r_Z3}) begin
                if (stim[r][4]) div_hi = div_hi + 1; else div_lo = div_lo + 1;
            end
        end
        if (div_hi == 0) begin
            $display("FAIL - the trace cannot tell this design from the same one clocked");
            $display("       on the opposite edge. Sample the CLK=1 rows, not only the");
            $display("       settled CLK=0 ones.");
            $fatal(1);
        end

        $display("PASS - %0d rows, closed loop proved over 2 passes, all 8 outputs move, diverges from the opposite edge on %0d CLK=1 rows and %0d CLK=0 rows",
                 NROWS, div_hi, div_lo);
        $finish;
    end

endmodule
