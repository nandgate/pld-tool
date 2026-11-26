// dk3cnt_tb - self-checking testbench for dk3cnt.
//
// The oracle is an INDEPENDENT reference counter kept in the testbench as a
// plain integer, not a re-derivation of the DUT's own state, and the LED
// outputs are checked against a slice of THAT. Checking the LEDs against the
// DUT's `cnt` would only prove the assigns are wired to something.
//
// Two instances, deliberately:
//
//   dut   WIDTH = 23   the geometry that is actually fitted and programmed.
//                      Run long enough for the 4-bit LED field to wrap twice,
//                      so the carry out of LED4 is exercised, not just into it.
//   tiny  WIDTH =  8   the same RTL at a width small enough to walk EVERY one
//                      of the 16 LED patterns many times over in no time.
//
// It writes build/dk3cnt.expect - the 16 LED patterns in the order they occur -
// so the sequence a human checks at the bench comes from the RTL.

`timescale 1ns/1ps

module dk3cnt_tb;

    localparam W_FULL  = 23;
    localparam W_TINY  = 8;
    // One full wrap of the 4-bit LED field at the fitted width, so the carry
    // OUT of LED4 (1111 -> 0000) is exercised and not just the carries into it.
    localparam CYCLES  = (1 << W_FULL) + (1 << (W_FULL-4));

    reg  clk = 0;
    wire l1, l2, l3, l4;                    // full-width DUT
    wire t1, t2, t3, t4;                    // tiny DUT

    integer  errors = 0;
    integer  i, fd;
    reg [W_FULL-1:0] ref_full;              // independent reference
    reg [W_TINY-1:0] ref_tiny;
    reg [15:0] seen_full, seen_tiny;        // which LED patterns occurred
    reg [3:0]  led_full, led_tiny, prev;

    dk3cnt #(.WIDTH(W_FULL)) dut
        (.CLK(clk), .LED1(l1), .LED2(l2), .LED3(l3), .LED4(l4));
    dk3cnt #(.WIDTH(W_TINY)) tiny
        (.CLK(clk), .LED1(t1), .LED2(t2), .LED3(t3), .LED4(t4));

    initial begin
        $dumpfile("dk3cnt.vcd");
        $dumpvars(1, dk3cnt_tb);            // level 1: 8M cycles of dut is too much
        fd = $fopen("dk3cnt.expect", "w");
        $fwrite(fd, "# LED4 LED3 LED2 LED1  (one line per change, 4-bit binary count)\n");

        // The design has no reset, so in simulation the counters start as X.
        // Force a known start and seed the references from it: what this
        // testbench checks is COUNTING, never an initial value.
        #1;
        force dut.cnt  = {W_FULL{1'b0}};
        force tiny.cnt = {W_TINY{1'b0}};
        #1;
        release dut.cnt;
        release tiny.cnt;
        ref_full = dut.cnt;
        ref_tiny = tiny.cnt;
        seen_full = 16'h0000;
        seen_tiny = 16'h0000;
        prev = 4'hx;

        for (i = 0; i < CYCLES; i = i + 1) begin
            clk = 1; #1;
            ref_full = ref_full + 1;
            ref_tiny = ref_tiny + 1;
            clk = 0; #1;

            if (dut.cnt !== ref_full) begin
                if (errors < 5)
                    $display("FAIL cycle %0d: cnt=%h expected %h", i, dut.cnt, ref_full);
                errors = errors + 1;
            end

            led_full = {l4, l3, l2, l1};
            led_tiny = {t4, t3, t2, t1};
            if (led_full !== ref_full[W_FULL-1 -: 4]) begin
                if (errors < 5)
                    $display("FAIL cycle %0d: LED4..1=%b expected %b",
                             i, led_full, ref_full[W_FULL-1 -: 4]);
                errors = errors + 1;
            end
            if (led_tiny !== ref_tiny[W_TINY-1 -: 4]) begin
                if (errors < 5)
                    $display("FAIL cycle %0d (tiny): LED4..1=%b expected %b",
                             i, led_tiny, ref_tiny[W_TINY-1 -: 4]);
                errors = errors + 1;
            end

            seen_full = seen_full | (16'd1 << led_full);
            seen_tiny = seen_tiny | (16'd1 << led_tiny);
            if (led_full !== prev) begin
                $fwrite(fd, "%b\n", led_full);
                prev = led_full;
            end
        end

        $fclose(fd);

        if (seen_full !== 16'hffff) begin
            $display("FAIL: full-width run saw only %h of the 16 LED patterns", seen_full);
            errors = errors + 1;
        end
        if (seen_tiny !== 16'hffff) begin
            $display("FAIL: tiny run saw only %h of the 16 LED patterns", seen_tiny);
            errors = errors + 1;
        end

        if (errors == 0)
            $display("PASS - %0d cycles, both widths, all 16 LED patterns seen", CYCLES);
        else begin
            $display("FAIL - %0d mismatch(es)", errors);
            $fatal(1);
        end
        $finish;
    end

endmodule
