// variable_blinky_tb - self-checking testbench for variable_blinky.v.
//
// The capacitor is modelled by clocks: once the part releases the pin, the pin
// reads high after `knob_clocks` clocks, the pot's setting. The part discharging
// shows as a strong 0 on the pin; the model's own drive is weak, as a
// resistor's would be.
//
// For each pot setting, one tick is
//   256 discharge clocks + knob_clocks + 3 (the synchroniser, and the clock
//   that ends the charge),
// so the LED changes state every 128 of those. The checks:
//   - reset: LED off, pin driving low (discharging)
//   - the LED's half-period is exactly 128 ticks, at three pot settings
//   - the pin is never driven high

`timescale 1ns/1ps

module variable_blinky_tb;

    reg  clk = 1'b0;
    reg  rst_n = 1'b0;
    wire knob;
    wire led;

    variable_blinky dut (.clk(clk), .rst_n(rst_n), .knob(knob), .led(led));

    always #125 clk = ~clk;              // 4 MHz

    integer errors = 0;
    integer t0, t1, want, got, i;
    integer settings [0:2];

    // ---- the capacitor and the pot -----------------------------------------
    integer knob_clocks = 50;
    integer charged_for = 0;
    reg     cap_high = 1'b0;

    assign (weak0, weak1) knob = cap_high;

    string  pin_state;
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
    task check_rate(input integer k);
        begin
            knob_clocks = k;
            @(led);                      // let the new setting take over
            @(led); t0 = $time;
            @(led); t1 = $time;
            got  = (t1 - t0) / 250;      // clocks
            want = 128 * (256 + k + 3);
            if (got == want)
                $display("PASS: pot = %0d clocks: LED changes every %0d clocks", k, got);
            else begin
                $display("FAIL: pot = %0d clocks: LED changes every %0d clocks, want %0d",
                         k, got, want);
                errors = errors + 1;
            end
        end
    endtask

    // A design whose LEDs stop changing would leave a wait below hanging:
    // give up after 1 s of simulated time.
    initial begin
        #1000000000;
        $display("FAIL: timeout -- the LED stopped changing");
        $finish;
    end

    initial begin
        $dumpfile("variable_blinky.vcd");
        $dumpvars(0, rst_n, knob, led);

        #1000;
        pin_state = $sformatf("%v", knob);
        if (led !== 1'b0 || pin_state != "St0") begin
            $display("FAIL: in reset, led = %b and the pin is %s; want 0 and St0",
                     led, pin_state);
            errors = errors + 1;
        end else
            $display("PASS: in reset, LED off and the pin discharging");
        @(negedge clk) rst_n = 1'b1;

        settings[0] = 50; settings[1] = 500; settings[2] = 2000;
        for (i = 0; i < 3; i = i + 1)
            check_rate(settings[i]);

        if (errors == 0) $display("ALL PASS");
        else             $display("%0d FAILED", errors);
        $finish;
    end

endmodule
