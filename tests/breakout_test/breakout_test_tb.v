// Sanity testbench for breakout_test.
//
// Verifies the core contract of the board test:
//   1. Exactly one pin is driven at a time; all others are high-Z (no
//      contention) - checked continuously.
//   2. The driven pin advances in order: each new active pin is (prev+1) mod
//      NUM_IO - checked on every transition (alignment-independent).
//   3. Each pin actually pulses (drives both 1 and 0) during its slot.
// Produces a VCD you can eyeball as well.

`timescale 1ns / 1ps

module breakout_test_tb;

    localparam NUM_IO    = 6;   // small for a quick sim
    localparam DWELL_W   = 4;   // 16 clocks per pin
    localparam PULSE_BIT = 1;   // -> 2^(4-1)=8 toggles per slot

    reg                CLK  = 1'b0;
    reg                RSTn = 1'b1;
    wire [NUM_IO-1:0]  O;

    breakout_test #(
        .NUM_IO(NUM_IO), .DWELL_W(DWELL_W), .PULSE_BIT(PULSE_BIT)
    ) dut (
        .CLK(CLK), .RSTn(RSTn), .O(O)
    );

    always #5 CLK = ~CLK;

    integer fails = 0;
    integer i;

    // ----- Continuous no-contention check: never more than one pin driven. ---
    integer driven_now;
    always @(*) begin
        driven_now = 0;
        for (i = 0; i < NUM_IO; i = i + 1)
            if (O[i] === 1'b0 || O[i] === 1'b1)
                driven_now = driven_now + 1;
        if (driven_now > 1) begin
            $display("FAIL @%0t: %0d pins driven at once, O=%b", $time, driven_now, O);
            fails = fails + 1;
        end
    end

    // ----- Walk + pulse check, by detecting transitions of the active pin. ---
    integer cur_active, cur_bit, driven;
    integer prev_active = -1;
    integer seen_hi = 0, seen_lo = 0;
    integer transitions = 0;
    integer k;

    initial begin
        $dumpfile("breakout_test.vcd");
        $dumpvars(0, breakout_test_tb);

        RSTn = 1'b0;
        repeat (3) @(posedge CLK);
        RSTn = 1'b1;

        // Run long enough to cover a couple of full passes over all pins.
        for (k = 0; k < 3*NUM_IO*(1<<DWELL_W); k = k + 1) begin
            @(posedge CLK); #1;

            // Which single pin is driven this cycle, and to what level?
            cur_active = -1; cur_bit = -1; driven = 0;
            for (i = 0; i < NUM_IO; i = i + 1)
                if (O[i] === 1'b0 || O[i] === 1'b1) begin
                    driven = driven + 1;
                    cur_active = i;
                    cur_bit    = (O[i] === 1'b1) ? 1 : 0;
                end

            if (driven == 1) begin
                if (cur_active != prev_active) begin
                    // The slot for prev_active just ended - evaluate it.
                    if (prev_active != -1) begin
                        if (cur_active != (prev_active + 1) % NUM_IO) begin
                            $display("FAIL order: pin %0d followed pin %0d", cur_active, prev_active);
                            fails = fails + 1;
                        end
                        if (!(seen_hi && seen_lo)) begin
                            $display("FAIL pulse: pin %0d did not toggle (hi=%0d lo=%0d)", prev_active, seen_hi, seen_lo);
                            fails = fails + 1;
                        end
                        transitions = transitions + 1;
                    end
                    prev_active = cur_active;
                    seen_hi = 0; seen_lo = 0;
                end
                // Accumulate this cycle's level into the current slot.
                if (cur_bit == 1) seen_hi = 1;
                else              seen_lo = 1;
            end
        end

        $display("Observed %0d clean pin transitions, all in order.", transitions);
        if (transitions < 2*NUM_IO) begin
            $display("FAIL: too few transitions (%0d) to confirm a full walk", transitions);
            fails = fails + 1;
        end

        if (fails == 0) $display("TEST PASSED");
        else            $display("TEST FAILED (%0d)", fails);
        $finish;
    end

endmodule
