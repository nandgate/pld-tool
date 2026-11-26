// pubhost_tb - the golden TRACE, written to build/pubhost.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: `<CLK><RSTn><GATE><EN><START><SEL0><SEL1> <T0><T1><T2><T3><Z0><Z1><Z2><Z3>`,
// columns named by the ORDER of the rows in pubhost.pins.
//
// NO `pullup` ON THE TRI-STATE PADS. The released rows record a real `z`,
// which becomes a `Z` token checked under both of minipro's pulls.
//
// THREE KINDS OF STEP, all three rows -- data settles, the event happens, the
// event is undone. The event is a CLK rise (units 0,1), a GATE rise (units 2,3,
// on a PRODUCT-TERM clock carried by an ordinary `in` pin), an RSTn assertion,
// or an EN deassertion. No input moves in the same transition as any of them.
//
// CLOSED LOOP: begins and ends on the same row -- RSTn asserted, clocks low,
// EN asserted, straps 0.

`timescale 1ns/1ps

module pubhost_tb;

    localparam STEPS = 480;
    localparam NROWS = 2 + 3*STEPS + 1;

    reg CLK, RSTn, GATE, EN, START, SEL0, SEL1;
    wire T0, T1, T2, T3, Z0, Z1, Z2, Z3;
    wire r_T0, r_T1, r_T2, r_T3, r_Z0, r_Z1, r_Z2, r_Z3;

    reg [6:0] stim [0:NROWS-1];     // {CLK, RSTn, GATE, EN, START, SEL0, SEL1}
    reg [7:0] obs1 [0:NROWS-1];     // {T0, T1, T2, T3, Z0, Z1, Z2, Z3}
    reg [7:0] obs2 [0:NROWS-1];

    integer f, i, r, pass, k, ph;
    integer div_hi, div_lo, stuck, zrows, zconcl, rrows;
    reg [7:0] seen0, seen1;
    reg [6:0] basev;

    pubhost dut (
        .CLK(CLK), .RSTn(RSTn), .GATE(GATE), .EN(EN),
        .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .T0(T0), .T1(T1), .T2(T2), .T3(T3),
        .Z0(Z0), .Z1(Z1), .Z2(Z2), .Z3(Z3)
    );

    pubhost refdut (
        .CLK(~CLK), .RSTn(RSTn), .GATE(~GATE), .EN(EN),
        .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .T0(r_T0), .T1(r_T1), .T2(r_T2), .T3(r_T3),
        .Z0(r_Z0), .Z1(r_Z1), .Z2(r_Z2), .Z3(r_Z3)
    );

    function is_r(input integer step);
        begin
            is_r = (step == 1) || (step == 121) || (step == 241) || (step == 361);
        end
    endfunction

    function is_z(input integer step);
        begin
            is_z = (step == 30)  || (step == 71)  || (step == 111) || (step == 151)
                || (step == 191) || (step == 231) || (step == 271) || (step == 312);
        end
    endfunction

    function clk_kind(input integer step);
        begin
            clk_kind = (step % 2) ? 1'b1 : 1'b0;
        end
    endfunction

    initial begin
        $dumpfile("pubhost.vcd");
        $dumpvars(0, pubhost_tb);

        // ---- build the stimulus ---------------------------------------------
        r = 0;
        stim[r] = 7'b0001000; r = r + 1;        // RSTn asserted, EN on <- loop close
        stim[r] = 7'b0101000; r = r + 1;        // release
        for (i = 1; i <= STEPS; i = i + 1) begin
            ph = (i - 1) / 120;
            basev = {1'b0, 1'b1, 1'b0, 1'b1,
                     (((i % 120) == 2) || ((i % 120) == 3)), ph[0], ph[1]};
            stim[r] = basev;
            if (is_r(i))          stim[r+1] = basev & 7'b1011111;   // assert RSTn
            else if (is_z(i))     stim[r+1] = basev & 7'b1110111;   // release EN
            else if (clk_kind(i)) stim[r+1] = basev | 7'b1000000;   // CLK rises
            else                  stim[r+1] = basev | 7'b0010000;   // GATE rises
            stim[r+2] = basev;
            r = r + 3;
        end
        stim[r] = 7'b0001000; r = r + 1;        // close the loop
        if (r != NROWS) begin
            $display("FAIL - built %0d rows, NROWS says %0d", r, NROWS);
            $fatal(1);
        end

        // ---- apply it twice ---------------------------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1)
            for (r = 0; r < NROWS; r = r + 1) begin
                {CLK, RSTn, GATE, EN, START, SEL0, SEL1} = stim[r];
                #10;
                if (pass == 1) obs1[r] = {T0,T1,T2,T3,Z0,Z1,Z2,Z3};
                else           obs2[r] = {T0,T1,T2,T3,Z0,Z1,Z2,Z3};
            end

        // ---- the loop must be closed -------------------------------------------
        // `z` is legitimate here, so the undefined check is per bit against x.
        for (r = 0; r < NROWS; r = r + 1) begin
            if (obs1[r] !== obs2[r]) begin
                $display("FAIL - not a closed loop: row %0d reads %b in pass 1, %b in pass 2.",
                         r, obs1[r], obs2[r]);
                $fatal(1);
            end
            for (k = 0; k < 8; k = k + 1)
                if (obs1[r][k] === 1'bx) begin
                    $display("FAIL - row %0d bit %0d is x: %b", r, k, obs1[r]);
                    $fatal(1);
                end
        end

        // ---- write the trace ----------------------------------------------------
        f = $fopen("pubhost.truth", "w");
        $fdisplay(f, "# CLK,RSTn,GATE,EN,START,SEL0,SEL1  T0,T1,T2,T3,Z0,Z1,Z2,Z3   -- ORDERED TRACE, needs --sequential");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b %b", stim[r], obs1[r]);
        $fclose(f);

        // ---- every output must move ------------------------------------------------
        seen0 = 0; seen1 = 0;
        for (r = 0; r < NROWS; r = r + 1)
            for (k = 0; k < 8; k = k + 1) begin
                if (obs1[r][k] === 1'b1) seen1[k] = 1'b1;
                if (obs1[r][k] === 1'b0) seen0[k] = 1'b1;
            end
        stuck = 0;
        for (k = 0; k < 8; k = k + 1) if (!(seen0[k] && seen1[k])) stuck = stuck + 1;
        if (stuck != 0) begin
            $display("FAIL - %0d output column(s) never take both values: 0-seen %b, 1-seen %b",
                     stuck, seen0, seen1);
            $fatal(1);
        end

        // ---- EN releases exactly the four TICKs, and nothing else ---------------------
        zrows = 0; zconcl = 0;
        for (r = 0; r < NROWS; r = r + 1)
            if (stim[r][3] === 1'b0) begin
                zrows = zrows + 1;
                for (k = 0; k < 8; k = k + 1) begin
                    if (k >= 4 && obs1[r][k] !== 1'bz) begin
                        $display("FAIL - row %0d has EN=0 but T bit %0d reads %b, not z",
                                 r, k, obs1[r][k]);
                        $fatal(1);
                    end
                    if (k < 4 && obs1[r][k] === 1'bz) begin
                        $display("FAIL - row %0d released Z bit %0d, which has no OE", r, k);
                        $fatal(1);
                    end
                end
                if (r > 0 && obs1[r-1][7:4] !== 4'bzzzz) zconcl = zconcl + 1;
            end
        if (zconcl == 0) begin
            $display("FAIL - no EN=0 row ever RELEASES a pad that was driving");
            $fatal(1);
        end

        // ---- the async clear must be shown doing something ----------------------------
        rrows = 0;
        for (r = 1; r < NROWS; r = r + 1)
            if (stim[r][5] === 1'b0 && obs1[r] !== obs1[r-1]) rrows = rrows + 1;
        if (rrows == 0) begin
            $display("FAIL - asserting RSTn never changes an output");
            $fatal(1);
        end

        // ---- ...and the EDGES must be observable ----------------------------------------
        div_hi = 0; div_lo = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            {CLK, RSTn, GATE, EN, START, SEL0, SEL1} = stim[r];
            #10;
            if ({T0,T1,T2,T3,Z0,Z1,Z2,Z3} !==
                {r_T0,r_T1,r_T2,r_T3,r_Z0,r_Z1,r_Z2,r_Z3}) begin
                if (stim[r][6] || stim[r][4]) div_hi = div_hi + 1;
                else                          div_lo = div_lo + 1;
            end
        end
        if (div_hi == 0) begin
            $display("FAIL - the trace cannot tell this design from the same one clocked");
            $display("       on the opposite edge.");
            $fatal(1);
        end

        $display("PASS - %0d rows, closed loop proved over 2 passes, all 8 outputs move, %0d high-Z rows (%0d conclusive), %0d async-clear rows change an output, diverges from the opposite edge on %0d clock-high rows and %0d clock-low rows",
                 NROWS, zrows, zconcl, rrows, div_hi, div_lo);
        $finish;
    end

endmodule
