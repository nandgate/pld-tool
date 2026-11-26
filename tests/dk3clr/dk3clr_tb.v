// dk3clr_tb - self-checking testbench for dk3clr.
//
// Three things are checked, and the middle one is the point of the design:
//
//   1. it still counts, against an INDEPENDENT reference (as in dk3cnt_tb);
//   2. the clear is ASYNCHRONOUS - asserted with the clock held still, with no
//      edge anywhere, the counter must go to zero anyway. A synchronous reset
//      passes check 3 and fails this one;
//   3. it is held while asserted, and counting resumes from zero on release.
//
// Check 2 is run at EVERY phase of the tiny instance's count, so the clear is
// not being tested from one lucky state.

`timescale 1ns/1ps

module dk3clr_tb;

    localparam W_FULL = 23;
    localparam W_TINY = 8;
    localparam CYCLES = (1 << 20);          // 4 LED increments at the fitted width

    reg  clk  = 0;
    reg  rstn = 1;
    wire l1, l2, l3, l4, t1, t2, t3, t4;

    integer errors = 0;
    integer i, fd;
    reg [W_FULL-1:0] ref_full;
    reg [W_TINY-1:0] ref_tiny;
    reg [15:0] seen_tiny;

    dk3clr #(.WIDTH(W_FULL)) dut
        (.CLK(clk), .RSTn(rstn), .LED1(l1), .LED2(l2), .LED3(l3), .LED4(l4));
    dk3clr #(.WIDTH(W_TINY)) tiny
        (.CLK(clk), .RSTn(rstn), .LED1(t1), .LED2(t2), .LED3(t3), .LED4(t4));

    task tick;
        begin
            clk = 1; #1;
            ref_full = ref_full + 1;
            ref_tiny = ref_tiny + 1;
            clk = 0; #1;
        end
    endtask

    task expect_zero(input [255:0] what);
        begin
            if (dut.cnt !== {W_FULL{1'b0}} || tiny.cnt !== {W_TINY{1'b0}}) begin
                $display("FAIL %0s: cnt=%h tiny=%h, expected both 0",
                         what, dut.cnt, tiny.cnt);
                errors = errors + 1;
            end
        end
    endtask

    initial begin
        $dumpfile("dk3clr.vcd");
        $dumpvars(1, dk3clr_tb);
        fd = $fopen("dk3clr.expect", "w");

        // ---- 1. power-on: assert the clear to establish a known state -----
        rstn = 0; #2;
        expect_zero("initial clear");
        ref_full = 0; ref_tiny = 0;
        rstn = 1; #1;

        // ---- 2. ASYNCHRONOUS: clear with the clock held still, every phase --
        // Walk the tiny counter through all 256 states; at each one, drop RSTn
        // with clk parked LOW and no edge in sight, and require zero.
        for (i = 0; i < 256; i = i + 1) begin
            tick;
            if (tiny.cnt !== ref_tiny) begin
                $display("FAIL phase %0d: tiny cnt=%h expected %h",
                         i, tiny.cnt, ref_tiny);
                errors = errors + 1;
            end
            clk = 0; #1;                    // clock parked; no edge follows
            rstn = 0; #1;
            expect_zero("async clear mid-count");
            // still no edge - it must STAY cleared
            #3;
            expect_zero("held clear, no clock");
            // and it must stay cleared ACROSS edges while held
            clk = 1; #1; clk = 0; #1;
            expect_zero("held clear, clocked");
            rstn = 1; #1;
            ref_full = 0; ref_tiny = 0;
        end
        $fwrite(fd, "# async clear verified at all 256 phases of the 8-bit instance\n");

        // ---- 3. it resumes from zero, and the full width still counts ------
        seen_tiny = 16'h0000;
        for (i = 0; i < CYCLES; i = i + 1) begin
            tick;
            if (dut.cnt !== ref_full) begin
                if (errors < 5)
                    $display("FAIL cycle %0d: cnt=%h expected %h", i, dut.cnt, ref_full);
                errors = errors + 1;
            end
            if ({l4, l3, l2, l1} !== ref_full[W_FULL-1 -: 4]) begin
                if (errors < 5)
                    $display("FAIL cycle %0d: LED4..1=%b expected %b",
                             i, {l4, l3, l2, l1}, ref_full[W_FULL-1 -: 4]);
                errors = errors + 1;
            end
            seen_tiny = seen_tiny | (16'd1 << {t4, t3, t2, t1});
        end
        if (seen_tiny !== 16'hffff) begin
            $display("FAIL: tiny run saw only %h of the 16 LED patterns", seen_tiny);
            errors = errors + 1;
        end
        $fwrite(fd, "# %0d cycles counted from zero after release\n", CYCLES);
        $fclose(fd);

        if (errors == 0)
            $display("PASS - async clear at 256 phases, %0d counted cycles", CYCLES);
        else begin
            $display("FAIL - %0d mismatch(es)", errors);
            $fatal(1);
        end
        $finish;
    end

endmodule
