// gateclk_tb - the golden TRACE, written to build/gateclk.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: `<GATE><CLK><RSTn><X0><X1><X2><X3><SIN> <S0><S1><S2><S3><W><G>`,
// columns named by the ORDER of the rows in gateclk.pins.
//
// TWO CLOCKS, AND ONE OF THEM IS AN ORDINARY INPUT. `GATE` is an `in` row
// that carries a PRODUCT-TERM clock, so it obeys every rule the `clk` column
// does: three rows per step, with the data inputs applied on a row where
// NEITHER `GATE` nor `CLK` moves. Here a careless two-row step would not merely
// lose setup margin -- a data change *is* an edge if it lands on the wrong pin,
// and the whole point of the design is which pin clocks what.
//
//   a  data inputs applied, both clocks low
//   b  the chosen clock rises   (GATE for a PT step, CLK for a global step)
//   c  it falls again
//
// CHECK ALL THREE ROWS. With both clocks back at 0, this design and the same
// design clocked on the opposite edge agree. See the divergence check at the
// bottom.
//
// CLOSED LOOP: the trace begins and ends on the same row -- reset asserted,
// both clocks low, every data input 0 -- because minipro replays the list.

`timescale 1ns/1ps

module gateclk_tb;

    localparam STEPS = 150;
    localparam NROWS = 2 + 3*STEPS + 1;

    reg CLK, GATE, RSTn, X0, X1, X2, X3, SIN;
    wire S0, S1, S2, S3, W, G;
    wire r_S0, r_S1, r_S2, r_S3, r_W, r_G;

    reg [7:0] stim [0:NROWS-1];         // {GATE, CLK, RSTn, X0, X1, X2, X3, SIN}
    reg [5:0] obs1 [0:NROWS-1];         // {S0, S1, S2, S3, W, G}
    reg [5:0] obs2 [0:NROWS-1];

    integer f, i, r, pass;
    integer div_edge, div_idle, stuck, g_moved, s_moved;
    reg [5:0] seen0, seen1;
    reg gs;

    gateclk dut (
        .GATE(GATE), .CLK(CLK), .RSTn(RSTn),
        .X0(X0), .X1(X1), .X2(X2), .X3(X3), .SIN(SIN),
        .S0(S0), .S1(S1), .S2(S2), .S3(S3), .W(W), .G(G)
    );

    // Opposite-edge reference: BOTH clock paths inverted, so a trace that cannot
    // see edge polarity on either the global net or the product term fails here.
    gateclk refdut (
        .GATE(~GATE), .CLK(~CLK), .RSTn(RSTn),
        .X0(X0), .X1(X1), .X2(X2), .X3(X3), .SIN(SIN),
        .S0(r_S0), .S1(r_S1), .S2(r_S2), .S3(r_S3), .W(r_W), .G(r_G)
    );

    // 1 = this step's edge is on GATE (the product-term clock), 0 = on GCLK2.
    function gate_step(input integer step);
        begin
            if (step <= 36)       gate_step = 1'b1;
            else if (step <= 56)  gate_step = 1'b0;
            else if (step <= 112) gate_step = (step % 2) ? 1'b1 : 1'b0;
            else if (step <= 132) gate_step = 1'b0;
            else                  gate_step = 1'b1;
        end
    endfunction

    initial begin
        $dumpfile("gateclk.vcd");
        $dumpvars(0, gateclk_tb);

        // ---- build the stimulus ---------------------------------------------
        r = 0;
        stim[r] = 8'b0;                 r = r + 1;   // reset asserted <- loop close
        stim[r] = 8'b00100000;          r = r + 1;   // release RSTn
        for (i = 1; i <= STEPS; i = i + 1) begin
            gs = gate_step(i);
            stim[r]   = {1'b0, 1'b0, 1'b1, ((i % 3) == 0), ((i % 5) < 2),
                         ((i % 7) < 3), ((i % 11) < 5), ((i % 13) < 6)};
            stim[r+1] = stim[r] | (gs ? 8'b10000000 : 8'b01000000);   // the edge
            stim[r+2] = stim[r];                                      // and back
            r = r + 3;
        end
        stim[r] = 8'b0;                 r = r + 1;   // close the loop
        if (r != NROWS) begin
            $display("FAIL - built %0d rows, NROWS says %0d", r, NROWS);
            $fatal(1);
        end

        // ---- apply it twice ---------------------------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1)
            for (r = 0; r < NROWS; r = r + 1) begin
                {GATE, CLK, RSTn, X0, X1, X2, X3, SIN} = stim[r];
                #10;
                if (pass == 1) obs1[r] = {S0, S1, S2, S3, W, G};
                else           obs2[r] = {S0, S1, S2, S3, W, G};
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
        f = $fopen("gateclk.truth", "w");
        $fdisplay(f, "# GATE,CLK,RSTn,X0,X1,X2,X3,SIN  S0,S1,S2,S3,W,G   -- ORDERED TRACE, needs --sequential");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b %b", stim[r], obs1[r]);
        $fclose(f);

        // ---- every output must move -----------------------------------------------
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

        // ---- what the design is ABOUT: which pin clocks what ------------------------
        // Across a GATE rise, the product-term-clocked cells may move and the
        // GCLK2-clocked one must NOT. A trace where G moves on a GATE edge, or
        // where no S* ever moves on one, is not testing a product-term clock.
        g_moved = 0; s_moved = 0;
        for (r = 1; r < NROWS; r = r + 1)
            if (stim[r][7] === 1'b1 && stim[r-1][7] === 1'b0) begin   // GATE rose
                if (obs1[r][0] !== obs1[r-1][0]) g_moved = g_moved + 1;
                if (obs1[r][5:2] !== obs1[r-1][5:2]) s_moved = s_moved + 1;
            end
        if (g_moved != 0) begin
            $display("FAIL - G moved on %0d GATE edge(s); it is clocked by GCLK2 and must not.",
                     g_moved);
            $fatal(1);
        end
        if (s_moved == 0) begin
            $display("FAIL - no S* output ever moves on a GATE edge: the product-term");
            $display("       clock is not being exercised by this trace.");
            $fatal(1);
        end

        // ---- ...and the EDGES must be observable -------------------------------------
        div_edge = 0; div_idle = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            {GATE, CLK, RSTn, X0, X1, X2, X3, SIN} = stim[r];
            #10;
            if ({S0,S1,S2,S3,W,G} !== {r_S0,r_S1,r_S2,r_S3,r_W,r_G}) begin
                if (stim[r][7] || stim[r][6]) div_edge = div_edge + 1;
                else                          div_idle = div_idle + 1;
            end
        end
        if (div_edge == 0) begin
            $display("FAIL - the trace cannot tell this design from the same one clocked");
            $display("       on the opposite edge. Sample the rows where a clock is HIGH.");
            $fatal(1);
        end

        $display("PASS - %0d rows, closed loop proved over 2 passes, all 6 outputs move, %0d GATE edges move an S* and none moves G, diverges from the opposite edge on %0d clock-high rows and %0d clock-low rows",
                 NROWS, s_moved, div_edge, div_idle);
        $finish;
    end

endmodule
