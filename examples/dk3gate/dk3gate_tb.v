// dk3gate_tb - exhaustive self-checking testbench. Four input states, so
// "exhaustive" is literal: every row of the table in dk3gate.v is driven and
// checked, and the run fails loudly on the first mismatch.
//
// It also writes build/dk3gate.expect - the same table, one row per line, in
// the order the LEDs are read on the board - so the expectations a human
// checks at the bench come from the RTL and never from the fuse map.

`timescale 1ns/1ps

module dk3gate_tb;

    reg  sw1, sw2;
    wire led1, led2, led3, led4;
    integer errors = 0;
    integer fd, i;

    dk3gate dut (.SW1(sw1), .SW2(sw2),
                 .LED1(led1), .LED2(led2), .LED3(led3), .LED4(led4));

    task check(input e1, input e2, input e3, input e4);
        begin
            #1;
            if ({led4, led3, led2, led1} !== {e4, e3, e2, e1}) begin
                $display("FAIL sw2=%b sw1=%b : LED4..1 = %b%b%b%b, expected %b%b%b%b",
                         sw2, sw1, led4, led3, led2, led1, e4, e3, e2, e1);
                errors = errors + 1;
            end
            $fwrite(fd, "%b %b %b %b %b %b\n", sw2, sw1, led4, led3, led2, led1);
        end
    endtask

    initial begin
        $dumpfile("dk3gate.vcd");
        $dumpvars(0, dk3gate_tb);
        fd = $fopen("dk3gate.expect", "w");
        $fwrite(fd, "# SW2 SW1  LED4 LED3 LED2 LED1\n");

        //                        LED1 LED2 LED3 LED4
        sw2 = 0; sw1 = 0; check(   0,   0,   0,   0);
        sw2 = 0; sw1 = 1; check(   1,   0,   0,   1);
        sw2 = 1; sw1 = 0; check(   0,   1,   0,   1);
        sw2 = 1; sw1 = 1; check(   1,   1,   1,   1);

        $fclose(fd);
        if (errors == 0) $display("PASS - all 4 input states match");
        else begin
            $display("FAIL - %0d mismatch(es)", errors);
            $fatal(1);
        end
        $finish;
    end

endmodule
