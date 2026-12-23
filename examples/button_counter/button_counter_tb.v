// button_counter_tb - self-checking testbench for button_counter.v.
//
// The button is modelled with bounce: a press is a burst of levels before it
// settles low, a release a burst before it settles high. Every level in a burst
// lasts at least 20 us, long enough for the part to see it.
//
//   press:   low 50 us, high 30 us, low 80 us, high 20 us, low 100 us,
//            high 40 us, then low                 -> 4 falling edges
//   release: high 60 us, low 30 us, high 50 us, low 20 us, then high
//                                                 -> 2 falling edges
//
// So one bouncy press and release shows the pin 6 presses.
// Checks:
//   - reset: count 0
//   - debounce off: one bouncy press counts 6
//   - debounce on: three bouncy presses count 3
//   - debounce on: two 10 ms presses are both ignored (the hold time does not
//     add up across presses)
//   - debounce on: a 15 ms press is ignored, an 18 ms press counts
//     (the hold time is 2^16 clocks, 16.4 ms)
//   - debounce on: a press counts while the button is still down, not on
//     release
//   - debounce off: a 15 ms press counts

`timescale 1ns/1ps

module button_counter_tb;

    reg        clk = 1'b0;
    reg        rst_n = 1'b0;
    reg        button = 1'b1;
    reg        debounce = 1'b1;
    wire [7:0] count;

    button_counter dut (.clk(clk), .rst_n(rst_n), .button(button),
                        .debounce(debounce), .count(count));

    always #125 clk = ~clk;              // 4 MHz

    integer errors = 0;

    // ---- the button -----------------------------------------------------------
    task bouncy_press(input integer hold_ms);
        begin
            button = 0; #50_000;
            button = 1; #30_000;
            button = 0; #80_000;
            button = 1; #20_000;
            button = 0; #100_000;
            button = 1; #40_000;
            button = 0; #(hold_ms * 1_000_000);
            button = 1; #60_000;
            button = 0; #30_000;
            button = 1; #50_000;
            button = 0; #20_000;
            button = 1; #30_000_000;      // 30 ms released
        end
    endtask

    task clean_press(input integer hold_us);
        begin
            button = 0; #(hold_us * 1_000);
            button = 1; #30_000_000;
        end
    endtask

    task expect_count(input integer want, input [8*48-1:0] what);
        if (count === want)
            $display("PASS: %0s: count = %0d", what, count);
        else begin
            $display("FAIL: %0s: count = %0d, want %0d", what, count, want);
            errors = errors + 1;
        end
    endtask

    initial begin
        $dumpfile("button_counter.vcd");
        $dumpvars(0, rst_n, button, debounce, count);

        #1000;
        expect_count(0, "in reset");
        @(negedge clk) rst_n = 1'b1;
        #1_000_000;

        debounce = 1'b0;
        bouncy_press(50);
        expect_count(6, "debounce off, one bouncy press");

        debounce = 1'b1;
        bouncy_press(50);
        bouncy_press(50);
        bouncy_press(50);
        expect_count(9, "debounce on, three more bouncy presses");

        clean_press(10_000);
        clean_press(10_000);
        expect_count(9, "debounce on, two 10 ms presses are ignored");
        clean_press(15_000);
        expect_count(9, "debounce on, a 15 ms press is ignored");
        clean_press(18_000);
        expect_count(10, "debounce on, an 18 ms press counts");

        button = 0; #20_000_000;
        expect_count(11, "debounce on, counted while still held");
        button = 1; #30_000_000;
        expect_count(11, "debounce on, and not again on release");

        debounce = 1'b0;
        clean_press(15_000);
        expect_count(12, "debounce off, a 15 ms press counts");

        if (errors == 0) $display("ALL PASS");
        else             $display("%0d FAILED", errors);
        $finish;
    end

endmodule
