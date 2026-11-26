// counter_tb - self-checking testbench for counter.v, and the trace
// build/counter.truth that `make test` plays at the part.
//
// The clock is the breakout's oscillator (counter.pins: clk on DIP 38), so the
// socket cannot step it: every vector spans many clock edges. The trace has no
// clock column. Each row is
//   <rst,load,en,d[0],d[1],d[2],d[3]> <q[0],q[1],q[2],q[3],prime_n>
// with columns in counter.pins row order.
//
// Three copies of the design see 1, 2 and 3 clock edges per row. Where they
// agree on q, the row expects their outputs; where they do not, it expects x.
// So reset, load, hold and the prime decoder are checked, and counting is not:
// how far the count gets depends on how long the vector lasts.
//
// Checks: an independent model gives the same expectations; the list played
// twice gives the same trace (minipro plays it twice); every output is
// expected both 0 and 1 somewhere.

`timescale 1ns/1ps

module counter_tb;

    localparam NROWS = 45;

    reg        rst, load, en;
    reg  [3:0] d;
    reg        c1, c2, c3;
    wire [3:0] q1, q2, q3;
    wire       p1, p2, p3;

    counter u1 (.clk(c1), .rst(rst), .load(load), .en(en), .d(d), .q(q1), .prime_n(p1));
    counter u2 (.clk(c2), .rst(rst), .load(load), .en(en), .d(d), .q(q2), .prime_n(p2));
    counter u3 (.clk(c3), .rst(rst), .load(load), .en(en), .d(d), .q(q3), .prime_n(p3));

    reg [6:0] stim [0:NROWS-1];          // {rst, load, en, d[0], d[1], d[2], d[3]}
    reg [4:0] exp1 [0:NROWS-1];          // {q[0], q[1], q[2], q[3], prime_n}
    reg [4:0] exp2 [0:NROWS-1];
    reg [4:0] mexp [0:NROWS-1];

    integer f, i, r, pass, k, known, fails;
    reg [4:0] seen0, seen1;

    // ---- independent model: priority rst > load > en > hold -----------------
    reg [3:0] m [1:3];
    function automatic prime_n_of(input [3:0] v);
        case (v)
            4'd2, 4'd3, 4'd5, 4'd7, 4'd11, 4'd13: prime_n_of = 1'b0;
            default:                              prime_n_of = 1'b1;
        endcase
    endfunction
    function automatic [3:0] next_q(input [3:0] v, input [6:0] s);
        if (s[6])      next_q = 4'd0;
        else if (s[5]) next_q = {s[0], s[1], s[2], s[3]};
        else if (s[4]) next_q = v + 4'd1;
        else           next_q = v;
    endfunction

    task automatic row(input s_rst, input s_load, input s_en, input [3:0] s_d);
        begin
            stim[r] = {s_rst, s_load, s_en, s_d[0], s_d[1], s_d[2], s_d[3]};
            r = r + 1;
        end
    endtask

    // Apply one row, give copy n its n clock edges, and return the expectation.
    task automatic play(input integer rr, output [4:0] e);
        begin
            {rst, load, en, d[0], d[1], d[2], d[3]} = stim[rr];
            #10;
            for (k = 1; k <= 3; k = k + 1) begin
                if (k <= 1) begin c1 = 1; end
                if (k <= 2) begin c2 = 1; end
                c3 = 1;
                #5;
                c1 = 0; c2 = 0; c3 = 0;
                #5;
            end
            if (q1 === q2 && q2 === q3 && ^q1 !== 1'bx)
                e = {q1[0], q1[1], q1[2], q1[3], p1};
            else
                e = 5'bxxxxx;
        end
    endtask

    initial begin
        $dumpfile("counter.vcd");
        $dumpvars(0, counter_tb);
        c1 = 0; c2 = 0; c3 = 0;

        // ---- stimulus ------------------------------------------------------
        r = 0;
        row(1, 0, 0, 4'd0);                              // reset
        row(0, 0, 0, 4'd9);                              // hold (d ignored)
        for (i = 0; i < 16; i = i + 1) begin             // every value, loaded
            row(0, 1, 0, i[3:0]);                        //   then held
            row(0, 0, 0, ~i[3:0]);
        end
        row(0, 1, 1, 4'd7);                              // load beats en
        row(0, 0, 1, 4'd0);                              // counting: unknown
        row(0, 0, 1, 4'd0);
        row(0, 0, 0, 4'd0);                              // held, still unknown
        row(1, 0, 1, 4'd0);                              // rst beats en
        row(0, 1, 0, 4'd12);                             // load 12
        row(1, 1, 1, 4'd15);                             // rst beats load and en
        row(0, 0, 1, 4'd0);                              // counting from 0
        row(0, 1, 0, 4'd5);                              // load ends it
        row(0, 0, 0, 4'd0);
        row(1, 0, 0, 4'd0);                              // reset: closes the loop
        if (r != NROWS) $fatal(1, "built %0d rows, NROWS is %0d", r, NROWS);

        // ---- play it twice, as minipro does ---------------------------------
        for (pass = 1; pass <= 2; pass = pass + 1)
            for (r = 0; r < NROWS; r = r + 1)
                if (pass == 1) play(r, exp1[r]);
                else           play(r, exp2[r]);
        for (r = 0; r < NROWS; r = r + 1)
            if (exp1[r] !== exp2[r])
                $fatal(1, "not a closed loop: row %0d expects %b, then %b", r, exp1[r], exp2[r]);

        // ---- the model, with 1, 2 and 3 edges per row -----------------------
        m[1] = 4'bxxxx; m[2] = 4'bxxxx; m[3] = 4'bxxxx;
        for (r = 0; r < NROWS; r = r + 1) begin
            for (k = 1; k <= 3; k = k + 1)
                for (i = 0; i < k; i = i + 1) m[k] = next_q(m[k], stim[r]);
            if (m[1] === m[2] && m[2] === m[3] && ^m[1] !== 1'bx)
                mexp[r] = {m[1][0], m[1][1], m[1][2], m[1][3], prime_n_of(m[1])};
            else
                mexp[r] = 5'bxxxxx;
        end
        fails = 0;
        for (r = 0; r < NROWS; r = r + 1)
            if (exp1[r] !== mexp[r]) begin
                if (fails < 8) $display("FAIL row %0d: design expects %b, model %b", r, exp1[r], mexp[r]);
                fails = fails + 1;
            end
        if (fails) $fatal(1, "%0d rows disagree with the model", fails);

        // ---- every output must be checked both ways ---------------------------
        seen0 = 0; seen1 = 0; known = 0;
        for (r = 0; r < NROWS; r = r + 1)
            if (exp1[r] !== 5'bxxxxx) begin
                known = known + 1;
                seen1 = seen1 |  exp1[r];
                seen0 = seen0 | ~exp1[r];
            end
        if ((seen0 & seen1) != 5'b11111)
            $fatal(1, "an output is never checked both ways: 0 seen %b, 1 seen %b", seen0, seen1);

        // ---- write the trace -----------------------------------------------------
        f = $fopen("counter.truth", "w");
        $fdisplay(f, "# rst,load,en,d[0],d[1],d[2],d[3]  q[0],q[1],q[2],q[3],prime_n  -- board-clocked; needs --sequential");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b %b", stim[r], exp1[r]);
        $fclose(f);

        $display("PASS - %0d rows, %0d checked, %0d left unchecked (counting); closed loop; matches the model",
                 NROWS, known, NROWS - known);
        $finish;
    end

endmodule
