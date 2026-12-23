// scanner_tb - self-checking testbench for scanner.v.
//
// The capacitor is modelled as in variable_blinky_tb: once the part releases
// the pin, the pin reads high after `knob_clocks` clocks, the pot's setting.
// The part discharging shows as a strong 0 on the pin; the model's own drive is
// weak, as a resistor's would be.
//
// One tick is 256 discharge clocks + knob_clocks + 3 (the synchroniser, and
// the clock that ends the charge), and the light moves every 64 ticks. Checks:
//   - reset: led[0] lit, the pin driving low (discharging)
//   - the light's path: led[0] up to led[7] and back, 30 steps, one LED at a time
//   - the time per step is exactly 64 ticks, at two pot settings
//   - the pin is never driven high

`timescale 1ns/1ps

module scanner_tb;

    reg        clk = 1'b0;
    reg        rst_n = 1'b0;
    wire       knob;
    wire [7:0] led;

    scanner dut (.clk(clk), .rst_n(rst_n), .knob(knob), .led(led));

    always #125 clk = ~clk;              // 4 MHz

    integer errors = 0;

    // ---- the capacitor and the pot -----------------------------------------
    integer knob_clocks = 50;
    integer charged_for = 0;
    reg     cap_high = 1'b0;
    string  pin_state;

    assign (weak0, weak1) knob = cap_high;

    always @(posedge clk) begin
        pin_state = $sformatf("%v", knob);
        if (pin_state == "St1") begin
            $display("FAIL: the part drove the knob pin high at %0t", $time);
            errors = errors + 1;
        end
        if (pin_state == "St0") begin    // the part is discharging
            charged_for = 0;
            cap_high <= 1'b0;
        end else begin
            charged_for = charged_for + 1;
            if (charged_for >= knob_clocks)
                cap_high <= 1'b1;
        end
    end

    // ---- checks -------------------------------------------------------------
    integer i, pos, dir, t0, t1, got, want;
    reg [7:0] expect_led;

    task check_rate(input integer k);
        begin
            knob_clocks = k;
            @(led);                      // let the new setting take over
            @(led); t0 = $time;
            @(led); t1 = $time;
            got  = (t1 - t0) / 250;      // clocks
            want = 64 * (256 + k + 3);
            if (got == want)
                $display("PASS: pot = %0d clocks: one step every %0d clocks", k, got);
            else begin
                $display("FAIL: pot = %0d clocks: one step every %0d clocks, want %0d",
                         k, got, want);
                errors = errors + 1;
            end
        end
    endtask

    // A design whose LEDs stop changing would leave a wait below hanging:
    // give up after 1 s of simulated time.
    initial begin
        #1000000000;
        $display("FAIL: timeout -- the LEDs stopped changing");
        $finish;
    end

    initial begin
        $dumpfile("scanner.vcd");
        $dumpvars(0, rst_n, knob, led);

        #1000;
        pin_state = $sformatf("%v", knob);
        if (led !== 8'b0000_0001 || pin_state != "St0") begin
            $display("FAIL: in reset, led = %b and the pin is %s; want 00000001 and St0",
                     led, pin_state);
            errors = errors + 1;
        end else
            $display("PASS: in reset, led[0] lit and the pin discharging");
        @(negedge clk) rst_n = 1'b1;

        // The path: positions 1..7, then 6..0, then 1..7 again.
        pos = 0; dir = 1;
        for (i = 0; i < 30; i = i + 1) begin
            @(led);
            #1;
            pos = pos + dir;
            if (pos == 7) dir = -1;
            if (pos == 0) dir = 1;
            expect_led = 8'b1 << pos;
            if (led !== expect_led) begin
                $display("FAIL: step %0d: led = %b, want %b", i + 1, led, expect_led);
                errors = errors + 1;
            end
        end
        if (errors == 0)
            $display("PASS: 30 steps, led[0] to led[7] and back, one LED at a time");

        check_rate(50);
        check_rate(500);

        if (errors == 0) $display("ALL PASS");
        else             $display("%0d FAILED", errors);
        $finish;
    end

endmodule
