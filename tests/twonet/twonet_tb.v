// twonet_tb - the golden TRACE, written to build/twonet.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: `<CLKA><CLKB><RSTn><DB> <A0><A1><A2><B0><B1><B2>`, columns named by
// the ORDER of the rows in twonet.pins.
//
// TWO GLOBAL CLOCK NETS, one edge per step, three rows per step:
//
//   a  DB applied, both clocks low
//   b  the chosen clock rises   (CLKA = GCLK2, CLKB = GCLK3)
//   c  it falls again
//
// Only one clock ever moves in a transition, and the data never moves with
// either -- which is what makes "group A moved and group B did not" a statement
// about the nets rather than about the fixture.
//
// CHECK ALL THREE ROWS. With both clocks back at 0, this design and the same
// design clocked on the opposite edge agree.
//
// CLOSED LOOP: begins and ends on the same row -- reset asserted, both clocks
// low, DB=0.

`timescale 1ns/1ps

module twonet_tb;

    localparam STEPS = 144;
    localparam NROWS = 2 + 3*STEPS + 1;

    reg CLKA, CLKB, RSTn, DB;
    wire A0, A1, A2, B0, B1, B2;
    wire r_A0, r_A1, r_A2, r_B0, r_B1, r_B2;

    reg [3:0] stim [0:NROWS-1];         // {CLKA, CLKB, RSTn, DB}
    reg [5:0] obs1 [0:NROWS-1];         // {A0, A1, A2, B0, B1, B2}
    reg [5:0] obs2 [0:NROWS-1];

    integer f, i, r, pass;
    integer div_hi, div_lo, stuck, a_only, b_only, crosstalk;
    reg [5:0] seen0, seen1;
    reg ca;

    twonet dut (
        .CLKA(CLKA), .CLKB(CLKB), .RSTn(RSTn), .DB(DB),
        .A0(A0), .A1(A1), .A2(A2), .B0(B0), .B1(B1), .B2(B2)
    );

    // Opposite-edge reference on BOTH nets.
    twonet refdut (
        .CLKA(~CLKA), .CLKB(~CLKB), .RSTn(RSTn), .DB(DB),
        .A0(r_A0), .A1(r_A1), .A2(r_A2), .B0(r_B0), .B1(r_B1), .B2(r_B2)
    );

    function clka_step(input integer step);
        begin
            if (step <= 24)       clka_step = 1'b1;
            else if (step <= 48)  clka_step = 1'b0;
            else if (step <= 104) clka_step = (step % 2) ? 1'b1 : 1'b0;
            else if (step <= 124) clka_step = 1'b0;
            else                  clka_step = 1'b1;
        end
    endfunction

    initial begin
        $dumpfile("twonet.vcd");
        $dumpvars(0, twonet_tb);

        // ---- build the stimulus ---------------------------------------------
        r = 0;
        stim[r] = 4'b0000; r = r + 1;               // reset asserted <- loop close
        stim[r] = 4'b0010; r = r + 1;               // release
        for (i = 1; i <= STEPS; i = i + 1) begin
            ca = clka_step(i);
            stim[r]   = {1'b0, 1'b0, 1'b1,
                         (((i % 13) == 0) || ((i % 13) == 1) || ((i % 13) == 2)
                       || ((i % 13) == 4) || ((i % 13) == 7) || ((i % 13) == 8))};
            stim[r+1] = stim[r] | (ca ? 4'b1000 : 4'b0100);      // the edge
            stim[r+2] = stim[r];                                  // and back
            r = r + 3;
        end
        stim[r] = 4'b0000; r = r + 1;               // close the loop
        if (r != NROWS) begin
            $display("FAIL - built %0d rows, NROWS says %0d", r, NROWS);
            $fatal(1);
        end

        // ---- apply it twice ---------------------------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1)
            for (r = 0; r < NROWS; r = r + 1) begin
                {CLKA, CLKB, RSTn, DB} = stim[r];
                #10;
                if (pass == 1) obs1[r] = {A0, A1, A2, B0, B1, B2};
                else           obs2[r] = {A0, A1, A2, B0, B1, B2};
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
        f = $fopen("twonet.truth", "w");
        $fdisplay(f, "# CLKA,CLKB,RSTn,DB  A0,A1,A2,B0,B1,B2   -- ORDERED TRACE, needs --sequential");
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
        for (i = 0; i < 6; i = i + 1) if (!(seen0[i] && seen1[i])) stuck = stuck + 1;
        if (stuck != 0) begin
            $display("FAIL - %0d output column(s) never change: 0-seen %b, 1-seen %b",
                     stuck, seen0, seen1);
            $fatal(1);
        end

        // ---- what the design is ABOUT: the two nets are SEPARATE ---------------------
        // Across a CLKA rise only group A may move; across a CLKB rise only group
        // B. A trace where neither group ever moves on its own net is not testing
        // two nets, and one where a group moves on the other's net is a fault.
        a_only = 0; b_only = 0; crosstalk = 0;
        for (r = 1; r < NROWS; r = r + 1) begin
            if (stim[r][3] === 1'b1 && stim[r-1][3] === 1'b0) begin      // CLKA rose
                if (obs1[r][2:0] !== obs1[r-1][2:0]) crosstalk = crosstalk + 1;
                if (obs1[r][5:3] !== obs1[r-1][5:3]) a_only = a_only + 1;
            end
            if (stim[r][2] === 1'b1 && stim[r-1][2] === 1'b0) begin      // CLKB rose
                if (obs1[r][5:3] !== obs1[r-1][5:3]) crosstalk = crosstalk + 1;
                if (obs1[r][2:0] !== obs1[r-1][2:0]) b_only = b_only + 1;
            end
        end
        if (crosstalk != 0) begin
            $display("FAIL - %0d edge(s) moved the group belonging to the OTHER clock net",
                     crosstalk);
            $fatal(1);
        end
        if (a_only == 0 || b_only == 0) begin
            $display("FAIL - a net is never shown clocking its own group (A %0d, B %0d)",
                     a_only, b_only);
            $fatal(1);
        end

        // ---- ...and the EDGES must be observable -------------------------------------
        div_hi = 0; div_lo = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            {CLKA, CLKB, RSTn, DB} = stim[r];
            #10;
            if ({A0,A1,A2,B0,B1,B2} !== {r_A0,r_A1,r_A2,r_B0,r_B1,r_B2}) begin
                if (stim[r][3] || stim[r][2]) div_hi = div_hi + 1;
                else                          div_lo = div_lo + 1;
            end
        end
        if (div_hi == 0) begin
            $display("FAIL - the trace cannot tell this design from the same one clocked");
            $display("       on the opposite edge.");
            $fatal(1);
        end

        $display("PASS - %0d rows, closed loop proved over 2 passes, all 6 outputs move, %0d CLKA edges move only group A and %0d CLKB edges only group B, 0 crosstalk, diverges from the opposite edge on %0d clock-high rows and %0d clock-low rows",
                 NROWS, a_only, b_only, div_hi, div_lo);
        $finish;
    end

endmodule
