// dk3io_tb - self-checking testbench for dk3io (tri-state and readback).
//
// The board's electricals are modelled with Verilog drive strengths, because
// they are the whole point of the design: the pin has a 1 kOhm pull-down and a
// 1 kOhm push to VccIO through SW8, and a CMOS output beats either. So the
// external agent drives WEAKLY and the DUT drives with default (strong)
// strength - exactly the contest that happens on the board.
//
// The three checks:
//   1. OE on  -> the pin follows the DUT's internal square wave, whatever the
//      switch does. Both switch positions are exercised at both wave phases.
//   2. OE off -> the pin follows the SWITCH, which is what makes hi-Z visible.
//   3. LED1 always equals the pin, and LED3 always equals the wave, so the
//      "blinks in step with LED3" observation the bench uses is the truth.
//
// Everything is walked at a small WIDTH so the wave changes every few cycles.

`timescale 1ns/1ps

module dk3io_tb;

    localparam WIDTH = 6;                   // cnt[5] toggles every 32 cycles

    reg clk = 0, rstn = 1, oen = 0, sw8 = 0;
    wire iop;
    wire led1, led2, led3;

    integer errors = 0, i, p, s;
    reg expect_pin;

    // The board: 1 kOhm pull-down, and SW8 pushing to VccIO through 1 kOhm.
    // Weak, so the DUT's strong driver wins - as on real silicon.
    assign (weak1, weak0) iop = sw8 ? 1'b1 : 1'b0;

    dk3io #(.WIDTH(WIDTH)) dut
        (.CLK(clk), .RSTn(rstn), .OEN(oen), .IOP(iop),
         .LED1(led1), .LED2(led2), .LED3(led3));

    task tick; begin clk = 1; #1; clk = 0; #1; end endtask

    // Advance until the DUT's wave has the requested value.
    task wave_to(input v);
        begin : w
            integer guard;
            for (guard = 0; guard < (1 << WIDTH) * 2; guard = guard + 1) begin
                if (dut.blink === v) disable w;
                tick;
            end
            $display("FAIL: wave never reached %b", v);
            errors = errors + 1;
        end
    endtask

    task probe(input oe_v, input sw_v, input wave_v);
        begin
            oen = oe_v; sw8 = sw_v;
            wave_to(wave_v);
            #1;
            expect_pin = oe_v ? wave_v : sw_v;
            if (iop !== expect_pin) begin
                $display("FAIL oe=%b sw8=%b wave=%b : pin=%b expected %b",
                         oe_v, sw_v, wave_v, iop, expect_pin);
                errors = errors + 1;
            end
            if (led1 !== iop) begin
                $display("FAIL oe=%b sw8=%b : LED1=%b but pin=%b", oe_v, sw_v, led1, iop);
                errors = errors + 1;
            end
            if (led2 !== oe_v || led3 !== wave_v) begin
                $display("FAIL oe=%b sw8=%b : LED2=%b LED3=%b", oe_v, sw_v, led2, led3);
                errors = errors + 1;
            end
        end
    endtask

    initial begin
        $dumpfile("dk3io.vcd");
        $dumpvars(0, dk3io_tb);
        rstn = 0; #2; rstn = 1; #1;

        // All 8 combinations of {OE, SW8, wave phase}, several times over.
        for (i = 0; i < 4; i = i + 1)
            for (p = 0; p < 2; p = p + 1)
                for (s = 0; s < 2; s = s + 1) begin
                    probe(1'b1, s[0], p[0]);        // driving
                    probe(1'b0, s[0], p[0]);        // released
                end

        if (errors == 0)
            $display("PASS - driven follows the wave, released follows the switch");
        else begin
            $display("FAIL - %0d mismatch(es)", errors);
            $fatal(1);
        end
        $finish;
    end

endmodule
