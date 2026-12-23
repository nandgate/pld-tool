// blinky_tb - self-checking testbench for blinky.v.
//
// Checks:
//   - reset: LED off
//   - after reset, the LED turns on after exactly 2^21 clocks and off 2^21
//     clocks after that

`timescale 1ns/1ps

module blinky_tb;

    reg  clk = 1'b0;
    reg  rst_n = 1'b0;
    wire led;

    blinky dut (.clk(clk), .rst_n(rst_n), .led(led));

    always #125 clk = ~clk;              // 4 MHz

    integer errors = 0;
    integer t0, t1, t2;

    task check(input integer got, input integer want, input [8*16-1:0] what);
        if (got == want)
            $display("PASS: %0s after %0d clocks", what, got);
        else begin
            $display("FAIL: %0s after %0d clocks, want %0d", what, got, want);
            errors = errors + 1;
        end
    endtask

    // A design whose LEDs stop changing would leave a wait below hanging:
    // give up after 2 s of simulated time.
    initial begin
        #2000000000;
        $display("FAIL: timeout -- the LED stopped changing");
        $finish;
    end

    initial begin
        $dumpfile("blinky.vcd");
        $dumpvars(0, rst_n, led);

        #1000;
        if (led !== 1'b0) begin
            $display("FAIL: in reset, led = %b; want 0", led);
            errors = errors + 1;
        end else
            $display("PASS: in reset, LED off");

        @(negedge clk) rst_n = 1'b1;
        t0 = $time;
        @(posedge led) t1 = $time;
        @(negedge led) t2 = $time;
        // reset is released half a clock before the first rising edge
        check((t1 - t0 + 125) / 250, 1 << 21, "LED on");
        check((t2 - t1) / 250, 1 << 21, "LED off");

        if (errors == 0) $display("ALL PASS");
        else             $display("%0d FAILED", errors);
        $finish;
    end

endmodule
