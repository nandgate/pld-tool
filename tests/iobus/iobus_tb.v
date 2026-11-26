// iobus_tb - writes build/iobus.truth, the socket test's trace (`make test`).
//
// build/iobus.truth: one row per step below. Input field CLK RSTn RD D0..D3,
// output field D0..D3 (.pins order; an io pad is a column in both). While the
// testbench owns the bus the D input columns hold what it drives and the output
// columns are `-`; otherwise the input columns are `-` and the output columns
// hold what the RTL puts on the pads -- 0/1 while the part drives, z released.
//
// The order of bus handover is what keeps the host (the socket tester) and the
// device from ever driving at once:
//
//   1. RD=0, host drives the bus with v
//   2. rising CLK  -> the part captures the pads into q
//   3. host RELEASES the bus (goes high-Z) ... only then
//   4. RD=1        -> the part drives its function of q back
//   5. RD=0        -> the part releases; the bus must float again

`timescale 1ns/1ps

module iobus_tb;

    reg CLK, RSTn, RD;
    reg host_en;              // does the testbench own the bus?
    reg [3:0] hostval;

    wire D0, D1, D2, D3;

    // The testbench's half of the bus - the counterpart of the tester switching
    // a pin between driving and sensing.
    assign D0 = host_en ? hostval[0] : 1'bz;
    assign D1 = host_en ? hostval[1] : 1'bz;
    assign D2 = host_en ? hostval[2] : 1'bz;
    assign D3 = host_en ? hostval[3] : 1'bz;

    iobus dut (
        .CLK(CLK), .RSTn(RSTn), .RD(RD),
        .D0(D0), .D1(D1), .D2(D2), .D3(D3)
    );

    integer f, t, v, nrow;
    reg [3:0] driven, released;
    reg [3:0] seen0, seen1, seenz;
    reg [6:0] stim [0:255];
    reg [7:0] obs  [0:255];        // per pad: {is_z, value}, D0 in bits 1:0
    reg       own  [0:255];

    // One trace row: settle, then record who owns the bus and what is on it.
    // A pad reading x means both sides drive it -- the one thing the
    // break-before-make order exists to prevent -- so the run stops.
    task row;
        integer b;
        reg [3:0] dv;
        begin
            #10;
            dv = {D3, D2, D1, D0};
            if (^dv === 1'bx && dv !== 4'bzzzz)
                for (b = 0; b < 4; b = b + 1)
                    if (dv[b] === 1'bx)
                        $fatal(1, "row %0d: D%0d reads x -- host and part both drive it", nrow, b);
            stim[nrow] = {CLK, RSTn, RD, hostval[0], hostval[1], hostval[2], hostval[3]};
            own[nrow] = host_en;
            for (b = 0; b < 4; b = b + 1) begin
                obs[nrow][2*b +: 2] = {dv[b] === 1'bz, dv[b] === 1'b1};
                if (!host_en) begin
                    if (dv[b] === 1'bz)      seenz[b] = 1'b1;
                    else if (dv[b] === 1'b1) seen1[b] = 1'b1;
                    else                     seen0[b] = 1'b1;
                end
            end
            nrow = nrow + 1;
        end
    endtask

    initial begin
        $dumpfile("iobus.vcd");
        $dumpvars(0, iobus_tb);

        $display("");
        $display("   in   | driven | released");
        $display("  ------+--------+---------");

        nrow = 0; seen0 = 0; seen1 = 0; seenz = 0;
        CLK = 1'b0; RD = 1'b0; host_en = 1'b0; hostval = 4'h0;
        RSTn = 1'b0; row(); RSTn = 1'b1; row();

        for (v = 0; v < 16; v = v + 1) begin
            // 1. host owns the bus and presents the value
            RD = 1'b0; host_en = 1'b1; hostval = v[3:0]; row();
            // 2. capture
            CLK = 1'b1; row(); CLK = 1'b0; row();
            // 3. host releases BEFORE the part is enabled
            host_en = 1'b0; row();
            // 4. part drives
            RD = 1'b1; row();
            driven = {D3, D2, D1, D0};
            // 5. part releases
            RD = 1'b0; row();
            released = {D3, D2, D1, D0};

            // driven/released were sampled as {D3,D2,D1,D0}, so index 0 is D0
            $display("  %b%b%b%b |  %b%b%b%b  |   %b%b%b%b",
                     hostval[0], hostval[1], hostval[2], hostval[3],
                     driven[0], driven[1], driven[2], driven[3],
                     released[0], released[1], released[2], released[3]);
        end

        $display("");

        // Every pad must be seen driven 0, driven 1 and released by the part,
        // checked BEFORE the trace is written, so a failing run leaves none.
        if (seen0 !== 4'b1111 || seen1 !== 4'b1111 || seenz !== 4'b1111)
            $fatal(1, "a pad is never seen at 0/1/z: 0 %b, 1 %b, z %b", seen0, seen1, seenz);
        f = $fopen("iobus.truth", "w");
        $fdisplay(f, "# CLK RSTn RD D0 D1 D2 D3 (- = host not driving)   D0 D1 D2 D3 (- = not checked)  -- ORDERED TRACE, needs --sequential");
        for (t = 0; t < nrow; t = t + 1)
            if (own[t])
                $fdisplay(f, "%b%b%b%b%b%b%b ----", stim[t][6], stim[t][5], stim[t][4],
                          stim[t][3], stim[t][2], stim[t][1], stim[t][0]);
            else
                $fdisplay(f, "%b%b%b---- %s%s%s%s", stim[t][6], stim[t][5], stim[t][4],
                          obs[t][1] ? "z" : (obs[t][0] ? "1" : "0"),
                          obs[t][3] ? "z" : (obs[t][2] ? "1" : "0"),
                          obs[t][5] ? "z" : (obs[t][4] ? "1" : "0"),
                          obs[t][7] ? "z" : (obs[t][6] ? "1" : "0"));
        $fclose(f);
        $display("socket trace (%0d rows) -> build/iobus.truth", nrow);
        $finish;
    end

endmodule
