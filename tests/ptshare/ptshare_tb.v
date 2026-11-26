// ptshare_tb - the golden TRACE, written to build/ptshare.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: `<CLK><RSTn><GATE><EN><START><SEL> <S0><C0><C1><C2><TICK><ACT><AUX><ASET>`,
// columns named by the ORDER of the rows in ptshare.pins.
//
// NO `pullup` ON THE TRI-STATE PADS. The released rows record a real `z`,
// `logicic.py` turns it into a `Z` token, and minipro checks it under BOTH
// pulls, so a released pad is told apart from one driven high.
//
// FOUR KINDS OF STEP, all three rows -- data settles, the event happens, the
// event is undone:
//
//   clock step   b  CLK rises, or GATE rises (a PRODUCT-TERM clock on an `in` pin)
//   async step   b  RSTn asserted, no clock edge -- the PT5 async SET
//   high-Z step  b  EN deasserted, no clock edge -- TICK and ACT release
//
// so no input ever moves in the same transition as any of those events.
//
// CLOSED LOOP: begins and ends on the same row -- RSTn asserted, clocks low,
// EN asserted, data 0.
//
// In the `is_r` schedule each index is a step whose predecessor really does show
// TICK=ACT=0, so the assertion is conclusive.

`timescale 1ns/1ps

module ptshare_tb;

    localparam STEPS = 160;
    localparam NROWS = 2 + 3*STEPS + 1;

    reg CLK, RSTn, GATE, EN, START, SEL;
    wire S0, C0, C1, C2, TICK, ACT, AUX, ASET;
    wire r_S0, r_C0, r_C1, r_C2, r_TICK, r_ACT, r_AUX, r_ASET;

    reg [5:0] stim [0:NROWS-1];         // {CLK, RSTn, GATE, EN, START, SEL}
    reg [7:0] obs1 [0:NROWS-1];         // {S0, C0, C1, C2, TICK, ACT, AUX, ASET}
    reg [7:0] obs2 [0:NROWS-1];

    integer f, i, r, pass, k;
    integer div_hi, div_lo, stuck, zrows, zconcl, rrows;
    reg [7:0] seen0, seen1;
    reg [5:0] basev;

    ptshare dut (
        .CLK(CLK), .RSTn(RSTn), .GATE(GATE), .EN(EN),
        .START(START), .SEL(SEL),
        .S0(S0), .C0(C0), .C1(C1), .C2(C2),
        .TICK(TICK), .ACT(ACT), .AUX(AUX), .ASET(ASET)
    );

    // Opposite-edge reference on both clock paths.
    ptshare refdut (
        .CLK(~CLK), .RSTn(RSTn), .GATE(~GATE), .EN(EN),
        .START(START), .SEL(SEL),
        .S0(r_S0), .C0(r_C0), .C1(r_C1), .C2(r_C2),
        .TICK(r_TICK), .ACT(r_ACT), .AUX(r_AUX), .ASET(r_ASET)
    );

    function clk_kind(input integer step);
        begin
            if (step <= 40)       clk_kind = 1'b1;
            else if (step <= 60)  clk_kind = 1'b0;
            else if (step <= 140) clk_kind = (step % 2) ? 1'b1 : 1'b0;
            else                  clk_kind = 1'b1;
        end
    endfunction

    function is_r(input integer step);
        begin
            is_r = (step == 30) || (step == 66)
                || (step == 110) || (step == 150);
        end
    endfunction

    function is_z(input integer step);
        begin
            is_z = (step == 24) || (step == 40) || (step == 68)
                || (step == 97) || (step == 112);
        end
    endfunction

    initial begin
        $dumpfile("ptshare.vcd");
        $dumpvars(0, ptshare_tb);

        // ---- build the stimulus ---------------------------------------------
        r = 0;
        stim[r] = 6'b000100; r = r + 1;             // RSTn asserted <- loop close
        stim[r] = 6'b010100; r = r + 1;             // release
        for (i = 1; i <= STEPS; i = i + 1) begin
            basev = {1'b0, 1'b1, 1'b0, 1'b1, ((i % 11) == 0), ((i % 40) < 20)};
            stim[r] = basev;
            if (is_r(i))            stim[r+1] = basev & 6'b101111;   // assert RSTn
            else if (is_z(i))       stim[r+1] = basev & 6'b111011;   // release EN
            else if (clk_kind(i))   stim[r+1] = basev | 6'b100000;   // CLK rises
            else                    stim[r+1] = basev | 6'b001000;   // GATE rises
            stim[r+2] = basev;
            r = r + 3;
        end
        stim[r] = 6'b000100; r = r + 1;             // close the loop
        if (r != NROWS) begin
            $display("FAIL - built %0d rows, NROWS says %0d", r, NROWS);
            $fatal(1);
        end

        // ---- apply it twice ---------------------------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1)
            for (r = 0; r < NROWS; r = r + 1) begin
                {CLK, RSTn, GATE, EN, START, SEL} = stim[r];
                #10;
                if (pass == 1) obs1[r] = {S0,C0,C1,C2,TICK,ACT,AUX,ASET};
                else           obs2[r] = {S0,C0,C1,C2,TICK,ACT,AUX,ASET};
            end

        // ---- the loop must be closed -------------------------------------------
        // `z` is a legitimate value here, so the undefined check is per bit
        // against 1'bx -- an XOR reduction would read x for a released pad and
        // reject every high-Z row.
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
        f = $fopen("ptshare.truth", "w");
        $fdisplay(f, "# CLK,RSTn,GATE,EN,START,SEL  S0,C0,C1,C2,TICK,ACT,AUX,ASET   -- ORDERED TRACE, needs --sequential");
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

        // ---- the OE shares PT5, so EN must release exactly TICK and ACT ---------------
        zrows = 0; zconcl = 0;
        for (r = 0; r < NROWS; r = r + 1)
            if (stim[r][2] === 1'b0) begin                     // EN deasserted
                zrows = zrows + 1;
                if (obs1[r][3] !== 1'bz || obs1[r][2] !== 1'bz) begin
                    $display("FAIL - row %0d has EN=0 but TICK/ACT read %b%b, not zz",
                             r, obs1[r][3], obs1[r][2]);
                    $fatal(1);
                end
                for (k = 0; k < 8; k = k + 1)
                    if (k != 2 && k != 3 && obs1[r][k] === 1'bz) begin
                        $display("FAIL - row %0d released bit %0d, which has no OE", r, k);
                        $fatal(1);
                    end
                // conclusive when the released pad was NOT already floating
                if (r > 0 && (obs1[r-1][3] !== 1'bz || obs1[r-1][2] !== 1'bz))
                    zconcl = zconcl + 1;
            end
        if (zconcl == 0) begin
            $display("FAIL - no EN=0 row ever RELEASES a pad that was driving");
            $fatal(1);
        end

        // ---- the async SET must be shown doing something -------------------------------
        rrows = 0;
        for (r = 1; r < NROWS; r = r + 1)
            if (stim[r][4] === 1'b0 && obs1[r] !== obs1[r-1]) rrows = rrows + 1;
        if (rrows == 0) begin
            $display("FAIL - asserting RSTn never changes an output");
            $fatal(1);
        end

        // ---- ...and the EDGES must be observable ----------------------------------------
        div_hi = 0; div_lo = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            {CLK, RSTn, GATE, EN, START, SEL} = stim[r];
            #10;
            if ({S0,C0,C1,C2,TICK,ACT,AUX,ASET} !==
                {r_S0,r_C0,r_C1,r_C2,r_TICK,r_ACT,r_AUX,r_ASET}) begin
                if (stim[r][5] || stim[r][3]) div_hi = div_hi + 1;
                else                          div_lo = div_lo + 1;
            end
        end
        if (div_hi == 0) begin
            $display("FAIL - the trace cannot tell this design from the same one clocked");
            $display("       on the opposite edge.");
            $fatal(1);
        end

        $display("PASS - %0d rows, closed loop proved over 2 passes, all 8 outputs move, %0d high-Z rows (%0d conclusive), %0d async-set rows change an output, diverges from the opposite edge on %0d clock-high rows and %0d clock-low rows",
                 NROWS, zrows, zconcl, rrows, div_hi, div_lo);
        $finish;
    end

endmodule
