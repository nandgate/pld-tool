// keeper_tb - the golden TRACE, written to build/keeper.truth for
// `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: `<d><en> <y>`, columns named by the ORDER of the rows in keeper.pins.
// An ORDERED trace, not a truth table: what a bus keeper holds depends on what
// was driven before it was released.
//
// THE SOCKET CAN SEE A BUS KEEPER AFTER ALL, and the reason is the two-pass
// pull. minipro plays every vector twice, once with a weak pull-up on the socket
// and once with a pull-down, and classifies a pin by what it reads in each:
//
//     driven / held HIGH   1 then 1   -> satisfies H
//     driven / held LOW    0 then 0   -> satisfies L
//     genuinely floating   1 then 0   -> satisfies Z
//
// A pad held by the keeper reads its HELD LEVEL under both pulls, which is the
// signature of a driven pin, not of a floating one. So `set keeper on` predicts
// `H`/`L` on a released pad where `keeper off` predicts `Z` -- a difference the
// table states.
//
// A PASS IS CONCLUSIVE; A FAILURE IS NOT. Nothing but a keeper explains a
// released pad reading its last driven level under both pulls. But if it reads
// `Z`, that is either "no keeper" or "the tester's pull is stronger than the
// keeper", and this instrument cannot separate them -- the keeper is a weak
// latch and minipro's pull is also weak. Report a failure as ambiguous; the
// rows below are built so that a PASS says as much as possible.
//
// THE HELD-VALUE MODEL COMES FROM `keeper.pins`, NOT FROM THE RTL AND NOT
// FROM A FUSE MAP. The RTL says `y = en ? d : 1'bz` and cannot say what a
// released pad settles to -- `set keeper on` is a DEVICE OPTION, so the one
// assignment below turns its documented meaning ("each floating pad is weakly
// held at its last driven logic level") into the expectation.
//
// THE TWO ROWS THAT CARRY THE RESULT are the ones where the pad is released AND
// `d` disagrees with the held value. Neither a leak from `d` through a broken OE
// nor a pad stuck at one level explains those.

`timescale 1ns/1ps

module keeper_tb;

    localparam NROWS = 6;

    reg  d, en;
    wire y;
    integer f, r, conclusive, i;
    reg [1:0] stim [0:NROWS-1];         // {d, en}
    reg       obs  [0:NROWS-1];         // y, as the pad settles
    reg       held;                     // the keeper's state
    reg       seen0, seen1;

    keeper dut (.d(d), .en(en), .y(y));

    initial begin
        $dumpfile("keeper.vcd");
        $dumpvars(0, keeper_tb);

        //            d  en     what the pad does
        stim[0] = 2'b11;    //  driven HIGH  <- establishes, closes the loop
        stim[1] = 2'b10;    //  released, keeper holds 1
        stim[2] = 2'b00;    //  released, d LOW, keeper still holds 1  <- conclusive
        stim[3] = 2'b01;    //  driven LOW
        stim[4] = 2'b00;    //  released, keeper holds 0
        stim[5] = 2'b10;    //  released, d HIGH, keeper still holds 0 <- conclusive

        held = 1'bx;
        for (r = 0; r < NROWS; r = r + 1) begin
            {d, en} = stim[r];
            #10;
            if (en) begin
                if (y !== d) begin
                    $display("FAIL - row %0d drives but y reads %b, not d=%b", r, y, d);
                    $fatal(1);
                end
                held   = y;             // the pad is driving; this is what it will hold
                obs[r] = y;
            end else begin
                if (y !== 1'bz) begin
                    $display("FAIL - row %0d has en=0 but the RTL does not release y (%b)",
                             r, y);
                    $fatal(1);
                end
                obs[r] = held;          // `set keeper on`: held at the last driven level
            end
        end

        f = $fopen("keeper.truth", "w");
        $fdisplay(f, "# d,en  y   -- ORDERED TRACE; a released pad is HELD, not floating");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b%b %b", stim[r][1], stim[r][0], obs[r]);
        $fclose(f);

        // ---- no row may expect Z, or the keeper is not being asserted -----------
        // (`z` is a legal token now, so this would be silently accepted.)
        for (r = 0; r < NROWS; r = r + 1)
            if (obs[r] === 1'bz) begin
                $display("FAIL - row %0d expects Z; with `set keeper on` no pad floats", r);
                $fatal(1);
            end

        // ---- the loop must be closed --------------------------------------------
        // Row 0 drives, so it does not depend on what the part held a moment
        // earlier -- which is what makes the trace safe to replay.
        if (stim[0][0] !== 1'b1) begin
            $display("FAIL - row 0 must DRIVE, or a replay starts from an unknown hold");
            $fatal(1);
        end

        // ---- the result rows: released, and d disagrees with the held value -------
        conclusive = 0;
        seen0 = 0; seen1 = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            if (stim[r][0] === 1'b0 && obs[r] !== stim[r][1]) conclusive = conclusive + 1;
            if (obs[r] === 1'b0) seen0 = 1'b1;
            if (obs[r] === 1'b1) seen1 = 1'b1;
        end
        if (conclusive < 2) begin
            $display("FAIL - only %0d row(s) release the pad with d disagreeing with the",
                     conclusive);
            $display("       held value. Fewer than two and a leak through a broken OE,");
            $display("       or a pad stuck at one level, would pass.");
            $fatal(1);
        end
        if (!(seen0 && seen1)) begin
            $display("FAIL - the keeper is only ever shown holding one level");
            $fatal(1);
        end

        $display("PASS - %0d rows, %0d conclusive held rows (released with d disagreeing), both levels held, no Z expected",
                 NROWS, conclusive);
        $finish;
    end

endmodule
