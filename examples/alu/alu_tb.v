// Testbench for alu.v
//
// The ALU is combinational, but we still benefit from a "clock" so the VCD
// has clean time steps and so $display lines line up with sample points.
//
// Strategy:
//   1. Walk through every opcode with a couple of representative operand pairs.
//   2. Self-check: compute the expected value in the testbench and compare.
//   3. Print PASS/FAIL per check, and a summary at the end.
`timescale 1ns / 1ps

module alu_tb;

    reg  [3:0] a, b;
    reg  [2:0] op;
    wire [3:0] y;
    wire       cout, zero;

    integer pass_count = 0;
    integer fail_count = 0;
    integer f, i, zeros;

    alu dut (
        .a    (a),
        .b    (b),
        .op   (op),
        .y    (y),
        .cout (cout),
        .zero (zero)
    );

    // Opcode names just for readable output.
    function [23:0] op_name;
        input [2:0] o;
        begin
            case (o)
                3'b000: op_name = "ADD";
                3'b001: op_name = "SUB";
                3'b010: op_name = "AND";
                3'b011: op_name = "OR ";
                3'b100: op_name = "XOR";
                3'b101: op_name = "NOT";
                3'b110: op_name = "SHL";
                3'b111: op_name = "SHR";
            endcase
        end
    endfunction

    // Apply inputs, wait a tick for combinational propagation,
    // then compare against expected y/cout.
    task check;
        input [3:0] in_a;
        input [3:0] in_b;
        input [2:0] in_op;
        input [3:0] exp_y;
        input       exp_cout;
        begin
            a  = in_a;
            b  = in_b;
            op = in_op;
            #1;  // let combinational logic settle
            if (y === exp_y && cout === exp_cout) begin
                $display("PASS  %s a=%b b=%b -> y=%b cout=%b zero=%b",
                         op_name(in_op), in_a, in_b, y, cout, zero);
                pass_count = pass_count + 1;
            end else begin
                $display("FAIL  %s a=%b b=%b -> y=%b cout=%b (expected y=%b cout=%b)",
                         op_name(in_op), in_a, in_b, y, cout, exp_y, exp_cout);
                fail_count = fail_count + 1;
            end
        end
    endtask

    initial begin
        $dumpfile("alu.vcd");
        $dumpvars(0, alu_tb);

        // ADD
        check(4'd3,  4'd5,  3'b000, 4'd8,  1'b0);   // 3+5=8
        check(4'd9,  4'd9,  3'b000, 4'd2,  1'b1);   // 9+9=18 -> 0010, carry
        check(4'd0,  4'd0,  3'b000, 4'd0,  1'b0);

        // SUB
        check(4'd7,  4'd3,  3'b001, 4'd4,  1'b0);   // 7-3=4
        check(4'd3,  4'd7,  3'b001, 4'd12, 1'b1);   // 3-7 -> 1100, borrow
        check(4'd5,  4'd5,  3'b001, 4'd0,  1'b0);

        // AND / OR / XOR
        check(4'b1100, 4'b1010, 3'b010, 4'b1000, 1'b0);
        check(4'b1100, 4'b1010, 3'b011, 4'b1110, 1'b0);
        check(4'b1100, 4'b1010, 3'b100, 4'b0110, 1'b0);

        // NOT (b ignored)
        check(4'b1010, 4'bxxxx, 3'b101, 4'b0101, 1'b0);

        // SHL
        check(4'b0011, 4'bxxxx, 3'b110, 4'b0110, 1'b0);  // no bit shifted out
        check(4'b1001, 4'bxxxx, 3'b110, 4'b0010, 1'b1);  // MSB shifted out

        // SHR
        check(4'b0110, 4'bxxxx, 3'b111, 4'b0011, 1'b0);
        check(4'b0001, 4'bxxxx, 3'b111, 4'b0000, 1'b1);  // LSB shifted out

        // Golden truth table for the socket test, build/alu.truth: all 2 048
        // input rows. Columns follow alu.pins -- a[0..3] b[0..3] op[0..2], then
        // y[0..3] cout zero. Expectations come from the RTL, never a fuse map.
        f = $fopen("alu.truth", "w");
        $fdisplay(f, "# a0-3 b0-3 op0-2 y0-3 cout zero");
        zeros = 0;
        for (i = 0; i < 2048; i = i + 1) begin
            {op, b, a} = i[10:0];
            #1;
            if (zero !== (y == 4'd0)) begin
                $display("FAIL  zero=%b with y=%b", zero, y);
                fail_count = fail_count + 1;
            end
            if (zero) zeros = zeros + 1;
            $fdisplay(f, "%b%b%b%b%b%b%b%b%b%b%b %b%b%b%b%b%b",
                      a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3],
                      op[0], op[1], op[2], y[0], y[1], y[2], y[3], cout, zero);
        end
        $fclose(f);
        // `zero` is the output this example exists for: a column
        // that never changes would guard nothing.
        if (zeros == 0 || zeros == 2048) begin
            $display("FAIL  zero never changes across the 2048 rows");
            fail_count = fail_count + 1;
        end
        $display("truth table: 2048 rows, zero=1 in %0d -> build/alu.truth", zeros);

        $display("");
        $display("=================================");
        $display("  PASS: %0d   FAIL: %0d", pass_count, fail_count);
        $display("=================================");
        if (fail_count != 0) $fatal(1);

        $finish;
    end

endmodule
