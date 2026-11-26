// dlatch_tb - golden TRACE for the transparent-latch design, written to
// build/dlatch.truth for `synth/atf15xx/logicic.py --sequential`.
//
// FORMAT: one row per applied vector, `<d><en_g><en_p> <q_glob><q_pt>`, the
// columns named by the ORDER of the rows in dlatch.pins. Not a truth table --
// an ordered trace, read top to bottom, each row a driven instant.
//
// ONE ROW IS ONE INSTANT. The socket drives every pin of a row at once, so
// each step is FOUR rows:
//
//   A  gates shut, d unchanged        -> both cells hold
//   B  gates shut, d MOVES            -> the hold observation: q must still
//                                        carry the old value while d disagrees
//   C  this step's gates applied      -> an open gate captures the new d
//   D  gates UNCHANGED, d MOVES AGAIN -> the discriminator: a transparent
//                                        latch FOLLOWS d here, a flip-flop does
//                                        not. Without this row the trace cannot
//                                        tell the two apart.
//
// ROW D IS THE WHOLE POINT. `d` moving while a gate is open is the only
// condition under which a latch and a posedge flop differ: a trace without it
// is byte-identical for a design with `lat_g` mutated to
// `always @(posedge en_g)`, so it would pass a flip-flop.
//
// The gate still never closes in the same transition that `d` moves (D -> A
// keeps `d` steady), so no row transition races a level-sensitive cell.
//
// Stimulus is a pure function of the step index, three coprime periods:
//
//   d     (i % 5) < 2      period 5
//   en_g  (i % 3) == 0     period 3   - open on one step in three
//   en_p  (i % 7) < 3      period 7
//
// THE TRACE MUST BE A CLOSED LOOP, and this testbench PROVES it rather than
// asserting it. minipro plays the whole list twice inside one powered
// transaction -- once with the socket pulled up, once pulled down -- and
// `--repeat` stacks more copies on top, so state carries from the end of one
// pass into the start of the next. A latch has no reset on this fabric, so the
// loop is closed by CONSTRUCTION: row 0 opens both gates with d = 0, which
// forces both cells whatever they held. Proved below by applying the whole
// sequence twice and requiring the passes to agree row for row.

`timescale 1ns/1ps

module dlatch_tb;

    localparam STEPS = 105;
    localparam NROWS = 1 + 4 * STEPS;       // row 0, then A/B/C/D per step

    reg  d, en_g, en_p;
    wire q_glob, q_pt;

    reg [2:0] stim [0:NROWS-1];             // {d, en_g, en_p}
    reg [1:0] obs1 [0:NROWS-1];             // {q_glob, q_pt}, pass 1
    reg [1:0] obs2 [0:NROWS-1];             //                 pass 2

    integer f, i, r, pass;
    integer hold_g, hold_p, differ, diverge;
    reg dv, gv, pv, dcur;

    dlatch dut (.d(d), .en_g(en_g), .en_p(en_p),
                .q_glob(q_glob), .q_pt(q_pt));

    // THE REFERENCE THAT MAKES THIS TEST ABOUT LATCHES. Same RTL shape, same
    // gate, but EDGE-triggered. The trace is required to diverge from it, so a
    // trace that cannot tell a latch from a flip-flop fails here instead of
    // passing on the part. (`negclk` carries a posedge reference for the same
    // reason.)
    reg ref_g, ref_p;
    always @(posedge en_g) ref_g <=  d;
    always @(posedge en_p) ref_p <= ~d;

    initial begin
        $dumpfile("dlatch.vcd");
        $dumpvars(0, dlatch_tb);

        // ---- build the stimulus --------------------------------------------
        // Row 0: both gates OPEN with d = 0 -- the state the loop closes on, and
        // it does not depend on what the part held a moment earlier.
        stim[0] = 3'b011;                       // d=0, en_g=1, en_p=1
        dcur    = 1'b0;
        r       = 1;
        for (i = 1; i <= STEPS; i = i + 1) begin
            dv = ((i % 5) < 2);
            gv = ((i % 3) == 0);
            pv = ((i % 7) < 3);
            stim[r]   = {dcur, 1'b0, 1'b0};     // A: gates shut, d unchanged
            dcur      = dv;
            stim[r+1] = {dcur, 1'b0, 1'b0};     // B: d moves, gates still shut
            stim[r+2] = {dcur, gv,   pv  };     // C: this step's gates
            dcur      = ~dcur;
            stim[r+3] = {dcur, gv,   pv  };     // D: gates HELD, d moves again
            r = r + 4;
        end

        // ---- apply it twice -------------------------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1) begin
            for (r = 0; r < NROWS; r = r + 1) begin
                {d, en_g, en_p} = stim[r];
                #10;
                if (pass == 1) obs1[r] = {q_glob, q_pt};
                else           obs2[r] = {q_glob, q_pt};
            end
        end

        // ---- the loop must be closed ----------------------------------------
        for (r = 0; r < NROWS; r = r + 1) begin
            if (obs1[r] !== obs2[r]) begin
                $display("FAIL - the trace is NOT a closed loop: row %0d reads %b in pass 1, %b in pass 2.",
                         r, obs1[r], obs2[r]);
                $display("       minipro replays the list, so a trace that does not return to its");
                $display("       starting state checks the right outputs against the wrong state.");
                $fatal(1);
            end
            if (obs1[r] === 2'bxx) begin
                $display("FAIL - row %0d is undefined; nothing has opened a gate yet", r);
                $fatal(1);
            end
        end

        // ---- write the trace -------------------------------------------------
        f = $fopen("dlatch.truth", "w");
        $fdisplay(f, "# d,en_g,en_p  q_glob,q_pt   -- ORDERED TRACE, needs --sequential");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b%b%b %b%b",
                      stim[r][2], stim[r][1], stim[r][0], obs1[r][1], obs1[r][0]);
        $fclose(f);

        // ---- the trace must actually test the thing ---------------------------
        // A conclusive HOLD: the gate is shut and the held value disagrees with
        // `d`, so a cell that ignored its gate reads differently. Rows with the
        // gate shut and the held value equal to `d` prove nothing.
        hold_g = 0; hold_p = 0; differ = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            if (stim[r][1] === 1'b0 && obs1[r][1] !== stim[r][2]) hold_g = hold_g + 1;
            if (stim[r][0] === 1'b0 && obs1[r][0] === stim[r][2]) hold_p = hold_p + 1;
            if (obs1[r][1] !== obs1[r][0]) differ = differ + 1;
        end
        if (hold_g == 0 || hold_p == 0) begin
            $display("FAIL - no conclusive hold observation (glob %0d, pt %0d)", hold_g, hold_p);
            $fatal(1);
        end
        // `q_pt` holds ~d, so the two columns must disagree somewhere -- that is
        // what makes swapping the two output pins a detectable error.
        if (differ == 0) begin
            $display("FAIL - q_glob and q_pt never disagree; a swapped output pin would pass");
            $fatal(1);
        end

        // ---- ...and it must be about LATCHES ----------------------------------
        // Replay the trace against the edge-triggered reference and require it to
        // diverge.
        diverge = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            {d, en_g, en_p} = stim[r];
            #10;
            if ({q_glob, q_pt} !== {ref_g, ref_p}) diverge = diverge + 1;
        end
        if (diverge == 0) begin
            $display("FAIL - the trace CANNOT tell a transparent latch from a posedge");
            $display("       flip-flop: every row agrees with the edge-triggered reference.");
            $display("       `d` must move while a gate is OPEN somewhere in the trace.");
            $fatal(1);
        end

        $display("PASS - %0d rows, closed loop proved over 2 passes, %0d + %0d conclusive holds, %0d rows distinguish the outputs, %0d rows diverge from a posedge flop",
                 NROWS, hold_g, hold_p, differ, diverge);
        $finish;
    end

endmodule
