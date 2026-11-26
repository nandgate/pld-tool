// setclr_tb - the golden TRACE, written to build/setclr.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: `<CLK><RSTn><A><B><C> <P0><P1><Y><Z><C0>`, columns named by the ORDER
// of the rows in setclr.pins.
//
// TWO KINDS OF STEP, BOTH THREE ROWS. RSTn drives the global clear AND the
// PT5 async set, so an assertion is an event in its own right and must not share
// a transition with anything else:
//
//   ordinary step   a  data inputs, CLK=0, RSTn released
//                   b  CLK rises
//                   c  CLK falls
//   async step      a  data inputs, CLK=0, RSTn released
//                   b  RSTn ASSERTED -- no clock edge; this is the observation
//                   c  RSTn released
//
// CLOSED LOOP: begins and ends on the same row -- RSTn asserted, clock low,
// data 0 -- because minipro replays the list.
//
// The `is_async` schedule: each index is a step whose PRECEDING state has
// P0=0, P1=0, Z=0 and C0=1, so one assertion drives several columns 0 -> 1 and
// C0 1 -> 0 in the same instant. An assertion onto columns that are already 1
// proves nothing.

`timescale 1ns/1ps

module setclr_tb;

    localparam STEPS = 140;
    localparam NROWS = 2 + 3*STEPS + 1;

    reg CLK, RSTn, A, B, C;
    wire P0, P1, Y, Z, C0;
    wire r_P0, r_P1, r_Y, r_Z, r_C0;

    reg [4:0] stim [0:NROWS-1];         // {CLK, RSTn, A, B, C}
    reg [4:0] obs1 [0:NROWS-1];         // {P0, P1, Y, Z, C0}
    reg [4:0] obs2 [0:NROWS-1];

    integer f, i, r, pass;
    integer div_hi, div_lo, stuck, asserted, conclusive;
    reg [4:0] seen0, seen1;

    setclr dut (
        .CLK(CLK), .RSTn(RSTn), .A(A), .B(B), .C(C),
        .P0(P0), .P1(P1), .Y(Y), .Z(Z), .C0(C0)
    );

    // Opposite-edge reference -- see the divergence check at the bottom.
    setclr refdut (
        .CLK(~CLK), .RSTn(RSTn), .A(A), .B(B), .C(C),
        .P0(r_P0), .P1(r_P1), .Y(r_Y), .Z(r_Z), .C0(r_C0)
    );

    function is_async(input integer step);
        begin
            is_async = (step == 15)  || (step == 29) || (step == 44)
                    || (step == 59)  || (step == 78) || (step == 93)
                    || (step == 108) || (step == 128);
        end
    endfunction

    initial begin
        $dumpfile("setclr.vcd");
        $dumpvars(0, setclr_tb);

        // ---- build the stimulus ---------------------------------------------
        r = 0;
        stim[r] = 5'b00000; r = r + 1;              // RSTn asserted <- loop close
        stim[r] = 5'b01000; r = r + 1;              // release
        for (i = 1; i <= STEPS; i = i + 1) begin
            stim[r] = {1'b0, 1'b1, ((i % 3) == 0), ((i % 5) < 2), ((i % 7) < 3)};
            if (is_async(i)) begin
                stim[r+1] = stim[r] & 5'b10111;     // b: ASSERT RSTn, no edge
                stim[r+2] = stim[r];                // c: release
            end else begin
                stim[r+1] = stim[r] | 5'b10000;     // b: CLK rises
                stim[r+2] = stim[r];                // c: CLK falls
            end
            r = r + 3;
        end
        stim[r] = 5'b00000; r = r + 1;              // close the loop
        if (r != NROWS) begin
            $display("FAIL - built %0d rows, NROWS says %0d", r, NROWS);
            $fatal(1);
        end

        // ---- apply it twice ---------------------------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1)
            for (r = 0; r < NROWS; r = r + 1) begin
                {CLK, RSTn, A, B, C} = stim[r];
                #10;
                if (pass == 1) obs1[r] = {P0, P1, Y, Z, C0};
                else           obs2[r] = {P0, P1, Y, Z, C0};
            end

        // ---- the loop must be closed -------------------------------------------
        for (r = 0; r < NROWS; r = r + 1) begin
            if (obs1[r] !== obs2[r]) begin
                $display("FAIL - not a closed loop: row %0d reads %b in pass 1, %b in pass 2.",
                         r, obs1[r], obs2[r]);
                $fatal(1);
            end
            if (^obs1[r] === 1'bx) begin
                $display("FAIL - row %0d is undefined", r);
                $fatal(1);
            end
        end

        // ---- write the trace ----------------------------------------------------
        f = $fopen("setclr.truth", "w");
        $fdisplay(f, "# CLK,RSTn,A,B,C  P0,P1,Y,Z,C0   -- ORDERED TRACE, needs --sequential");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b %b", stim[r], obs1[r]);
        $fclose(f);

        // ---- every output must move ------------------------------------------------
        seen0 = 0; seen1 = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            seen1 = seen1 |  obs1[r];
            seen0 = seen0 | ~obs1[r];
        end
        stuck = 0;
        for (i = 0; i < 5; i = i + 1) if (!(seen0[i] && seen1[i])) stuck = stuck + 1;
        if (stuck != 0) begin
            $display("FAIL - %0d output column(s) never change: 0-seen %b, 1-seen %b",
                     stuck, seen0, seen1);
            $fatal(1);
        end

        // ---- what the design is ABOUT: one pin, a SET and a CLEAR at once ----------
        // On every row where RSTn is asserted, the PT5 async-set registers must
        // read 1 and the global-clear control must read 0. Conclusive when that
        // is a CHANGE from the row before -- the assertion did it.
        asserted = 0; conclusive = 0;
        for (r = 0; r < NROWS; r = r + 1)
            if (stim[r][3] === 1'b0) begin
                asserted = asserted + 1;
                if (obs1[r][4] !== 1'b1 || obs1[r][3] !== 1'b1) begin
                    $display("FAIL - row %0d has RSTn asserted but P0P1 read %b%b, not 11",
                             r, obs1[r][4], obs1[r][3]);
                    $fatal(1);
                end
                if (obs1[r][0] !== 1'b0) begin
                    $display("FAIL - row %0d has RSTn asserted but C0 reads 1, not cleared", r);
                    $fatal(1);
                end
                if (r > 0 && obs1[r] !== obs1[r-1]) conclusive = conclusive + 1;
            end
        if (conclusive == 0) begin
            $display("FAIL - no assertion of RSTn ever CHANGES an output: the set and");
            $display("       the clear are never shown doing anything.");
            $fatal(1);
        end

        // ---- ...and the EDGE must be observable --------------------------------------
        div_hi = 0; div_lo = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            {CLK, RSTn, A, B, C} = stim[r];
            #10;
            if ({P0,P1,Y,Z,C0} !== {r_P0,r_P1,r_Y,r_Z,r_C0}) begin
                if (stim[r][4]) div_hi = div_hi + 1; else div_lo = div_lo + 1;
            end
        end
        if (div_hi == 0) begin
            $display("FAIL - the trace cannot tell this design from the same one clocked");
            $display("       on the opposite edge.");
            $fatal(1);
        end

        $display("PASS - %0d rows, closed loop proved over 2 passes, all 5 outputs move, %0d RSTn-asserted rows with %0d conclusive, diverges from the opposite edge on %0d CLK=1 rows and %0d CLK=0 rows",
                 NROWS, asserted, conclusive, div_hi, div_lo);
        $finish;
    end

endmodule
