// bargraph_tb - self-checking testbench for bargraph.v.
//
// The capacitor is modelled as in variable_blinky_tb: once the part releases
// the pin, the pin reads high after `knob_clocks` clocks, the pot's setting.
// The part discharging shows as a strong 0 on the pin; the model's own drive is
// weak, as a resistor's would be.
//
// The part counts the clocks from releasing the pin to seeing it high through
// its synchroniser: knob_clocks + 2. Every STEP of those is one LED, up to 8.
// Checks:
//   - reset: no LED lit, the pin driving low (discharging)
//   - at eight pot settings, either side of the LED boundaries and past the
//     top, the LEDs in both modes:
//       bar: every LED up to the level;  dot: only the LED at the level
//   - the LEDs hold still through a whole measurement: they change only when
//     a measurement ends
//   - the pin is never driven high

`timescale 1ns/1ps

module bargraph_tb;

    reg        clk = 1'b0;
    reg        rst_n = 1'b0;
    reg        bar = 1'b1;
    wire       knob;
    wire [7:0] led;

    bargraph dut (.clk(clk), .rst_n(rst_n), .knob(knob), .bar(bar), .led(led));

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
    integer step, level, n, changes, prior;

    always @(led) changes = changes + 1;
    reg [7:0] want_bar, want_dot;

    task check_knob(input integer k);
        begin
            knob_clocks = k;
            @(measured);                 // let the new setting take over
            @(measured);
            #1;
            level = (k + 2) / step;
            if (level > 8) level = 8;
            want_bar = (9'd1 << level) - 1;
            want_dot = level == 0 ? 8'd0 : 8'd1 << (level - 1);
            bar = 1'b1; #1;
            if (led !== want_bar) begin
                $display("FAIL: pot = %0d clocks, bar: led = %b, want %b", k, led, want_bar);
                errors = errors + 1;
            end
            bar = 1'b0; #1;
            if (led !== want_dot) begin
                $display("FAIL: pot = %0d clocks, dot: led = %b, want %b", k, led, want_dot);
                errors = errors + 1;
            end
            bar = 1'b1; #1;
            prior = changes;
            @(measured);                 // same pot: nothing may move
            #1;
            if (changes != prior) begin
                $display("FAIL: pot = %0d clocks: the LEDs changed %0d times during one measurement",
                         k, changes - prior);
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
        $dumpfile("bargraph.vcd");
        $dumpvars(0, rst_n, bar, knob, led);
        step = dut.STEP;

        #1000;
        pin_state = $sformatf("%v", knob);
        if (led !== 8'd0 || pin_state != "St0") begin
            $display("FAIL: in reset, led = %b and the pin is %s; want 00000000 and St0",
                     led, pin_state);
            errors = errors + 1;
        end else
            $display("PASS: in reset, no LED lit and the pin discharging");
        @(negedge clk) rst_n = 1'b1;

        n = 0;
        changes = 0;
        check_knob(0);                   // level 0
        check_knob(step - 3);            // level 0, one clock short of 1
        check_knob(step - 2);            // level 1
        check_knob(3 * step - 2);        // level 3
        check_knob(5 * step + 100);      // level 5
        check_knob(8 * step - 3);        // level 7, one clock short of 8
        check_knob(8 * step - 2);        // level 8
        check_knob(20 * step);           // past the top: still 8
        if (errors == 0)
            $display("PASS: %0d pot settings, bar and dot (STEP = %0d clocks)", n, step);

        if (errors == 0) $display("ALL PASS");
        else             $display("%0d FAILED", errors);
        $finish;
    end

endmodule
