// cntr_tb - writes cntr.truth, the ordered trace `logicic.py --trace` plays at
// the part (in a project: TEST_ARGS := --sequential).
//
// Columns are named by cntr.pins row order: <clk,rst> <q[0],q[1],q[2],q[3]>.
// The clock is a LEVEL column; each step is three rows -- inputs with the clock
// low, the rising edge, the falling edge -- so no input moves with an edge.
//
// Three checks, each a reason the trace could test less than it seems to:
//   * closed loop: minipro plays the list twice in one powered run, so the trace
//     starts and ends with reset asserted and two passes must read the same;
//   * every output column changes, or it would pass with the pin stuck;
//   * the trace tells this design from the same one on the FALLING edge (refdut),
//     on clock-high rows. The C-pulse sweep cannot: it reads after both edges.

`timescale 1ns/1ps

module cntr_tb;

    localparam STEPS = 18;               // wraps past 15, so q[3] falls too
    localparam NROWS = 2 + 3*STEPS + 1;

    reg clk, rst;
    wire [3:0] q, r_q;

    reg [1:0] stim [0:NROWS-1];          // {clk, rst}
    reg [3:0] obs1 [0:NROWS-1];          // {q[0], q[1], q[2], q[3]}
    reg [3:0] obs2 [0:NROWS-1];

    integer f, i, r, pass, div_hi, div_lo;
    reg [3:0] seen0, seen1;

    cntr dut    (.clk(clk),  .rst(rst), .q(q));
    cntr refdut (.clk(~clk), .rst(rst), .q(r_q));

    task apply(input integer row);
        begin
            {clk, rst} = stim[row];
            #10;
        end
    endtask

    initial begin
        $dumpfile("cntr.vcd");
        $dumpvars(0, cntr_tb);

        r = 0;
        stim[r] = 2'b01; r = r + 1;                      // reset, clock low
        stim[r] = 2'b00; r = r + 1;                      // release
        for (i = 1; i <= STEPS; i = i + 1) begin
            stim[r]   = 2'b00;
            stim[r+1] = 2'b10;                           // rising edge
            stim[r+2] = 2'b00;                           // falling edge
            r = r + 3;
        end
        stim[r] = 2'b01; r = r + 1;                      // reset: closes the loop
        if (r != NROWS) $fatal(1, "built %0d rows, NROWS is %0d", r, NROWS);

        for (pass = 1; pass <= 2; pass = pass + 1)
            for (r = 0; r < NROWS; r = r + 1) begin
                apply(r);
                if (pass == 1) obs1[r] = {q[0], q[1], q[2], q[3]};
                else           obs2[r] = {q[0], q[1], q[2], q[3]};
            end

        seen0 = 0; seen1 = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            if (obs1[r] !== obs2[r])
                $fatal(1, "not a closed loop: row %0d reads %b, then %b", r, obs1[r], obs2[r]);
            if (^obs1[r] === 1'bx)
                $fatal(1, "row %0d is undefined: %b", r, obs1[r]);
            seen1 = seen1 |  obs1[r];
            seen0 = seen0 | ~obs1[r];
        end
        if ((seen0 & seen1) != 4'b1111)
            $fatal(1, "an output never changes: 0 seen %b, 1 seen %b", seen0, seen1);

        div_hi = 0; div_lo = 0;
        for (r = 0; r < NROWS; r = r + 1) begin
            apply(r);
            if (q !== r_q)
                if (stim[r][1]) div_hi = div_hi + 1; else div_lo = div_lo + 1;
        end
        if (div_hi == 0)
            $fatal(1, "the trace cannot tell a rising-edge counter from a falling-edge one");

        f = $fopen("cntr.truth", "w");
        $fdisplay(f, "# clk,rst  q[0],q[1],q[2],q[3]   -- ordered trace");
        for (r = 0; r < NROWS; r = r + 1)
            $fdisplay(f, "%b %b", stim[r], obs1[r]);
        $fclose(f);

        $display("PASS - %0d rows, closed loop over 2 passes, all 4 outputs change, differs from the falling-edge counter on %0d clock-high and %0d clock-low rows",
                 NROWS, div_hi, div_lo);
        $finish;
    end

endmodule
