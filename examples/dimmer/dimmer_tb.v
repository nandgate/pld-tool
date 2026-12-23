// dimmer_tb - self-checking testbench for dimmer.v.
//
// The capacitor is modelled as in bargraph_tb: once the part releases the pin,
// the pin reads high after `knob_clocks` clocks, the pot's setting. The part
// discharging shows as a strong 0 on the pin; the model's own drive is weak,
// as a resistor's would be.
//
// The part counts the clocks from releasing the pin to seeing it high through
// its synchroniser: knob_clocks + 2. Every STEP of those is one level, up to
// 63. Checks:
//   - reset: LED off, the pin driving low (discharging)
//   - at eight pot settings, either side of the level boundaries and past the
//     top, over 1024 clocks: the LED is on for 16 * level of them, and turns
//     on 16 times (once every 64 clocks), or never at level 0
//   - the pin is never driven high

`timescale 1ns/1ps

module dimmer_tb;

    reg  clk = 1'b0;
    reg  rst_n = 1'b0;
    wire knob;
    wire led;

    dimmer dut (.clk(clk), .rst_n(rst_n), .knob(knob), .led(led));

    always #125 clk = ~clk;              // 4 MHz

    integer errors = 0;

    // ---- the capacitor and the pot -----------------------------------------
    integer knob_clocks = 50;
    integer charged_for = 0;
    reg     cap_high = 1'b0;
    string  pin_state, last_state = "";
    event   measured;                    // the part has just ended a charge

    assign (weak0, weak1) knob = cap_high;

    always @(posedge clk) begin
        pin_state = $sformatf("%v", knob);
        if (pin_state == "St1") begin
            $display("FAIL: the part drove the knob pin high at %0t", $time);
            errors = errors + 1;
        end
        if (pin_state == "St0") begin    // the part is discharging
            if (last_state != "St0" && last_state != "")
                -> measured;
            charged_for = 0;
            cap_high <= 1'b0;
        end else begin
            charged_for = charged_for + 1;
            if (charged_for >= knob_clocks)
                cap_high <= 1'b1;
        end
        last_state = pin_state;
    end

    // ---- checks -------------------------------------------------------------
    integer step, level, n, on, rises, c, want_rises;
    reg     was;

    task check_knob(input integer k);
        begin
            knob_clocks = k;
            @(measured);                 // let the new setting take over
            @(measured);
            level = (k + 2) / step;
            if (level > 63) level = 63;
            want_rises = level == 0 ? 0 : 16;
            on = 0;
            rises = 0;
            @(negedge clk) was = led;
            for (c = 0; c < 1024; c = c + 1) begin
                @(negedge clk);
                if (led) on = on + 1;
                if (led && !was) rises = rises + 1;
                was = led;
            end
            if (on != 16 * level || rises != want_rises) begin
                $display("FAIL: pot = %0d clocks: LED on %0d of 1024 clocks, turned on %0d times; want %0d and %0d",
                         k, on, rises, 16 * level, want_rises);
                errors = errors + 1;
            end
            n = n + 1;
        end
    endtask

    // A design that stops measuring would leave a wait below hanging: give up
    // after 1 s of simulated time.
    initial begin
        #1000000000;
        $display("FAIL: timeout -- the part stopped measuring");
        $finish;
    end

    initial begin
        $dumpfile("dimmer.vcd");
        $dumpvars(0, rst_n, knob, led);
        step = dut.STEP;

        #1000;
        pin_state = $sformatf("%v", knob);
        if (led !== 1'b0 || pin_state != "St0") begin
            $display("FAIL: in reset, led = %b and the pin is %s; want 0 and St0",
                     led, pin_state);
            errors = errors + 1;
        end else
            $display("PASS: in reset, LED off and the pin discharging");
        @(negedge clk) rst_n = 1'b1;

        n = 0;
        check_knob(0);                   // level 0
        check_knob(step - 3);            // level 0, one clock short of 1
        check_knob(step - 2);            // level 1
        check_knob(10 * step + 50);      // level 10
        check_knob(40 * step - 2);       // level 40
        check_knob(63 * step - 3);       // level 62, one clock short of 63
        check_knob(63 * step - 2);       // level 63
        check_knob(100 * step);          // past the top: still 63
        if (errors == 0)
            $display("PASS: %0d pot settings, LED on-time and cycle (STEP = %0d clocks)", n, step);

        if (errors == 0) $display("ALL PASS");
        else             $display("%0d FAILED", errors);
        $finish;
    end

endmodule
