// constout_tb - sweeps both inputs and writes the golden truth table to
// build/constout.truth for `make test`. Expectations come from
// the RTL, never from the fuse map.
`timescale 1ns/1ps
module constout_tb;
    reg a, b;
    wire y, z, w;
    integer f, i, ones, zeros;

    constout dut (.a(a), .b(b), .y(y), .z(z), .w(w));

    initial begin
        $dumpfile("constout.vcd");
        $dumpvars(0, constout_tb);
        f = $fopen("constout.truth", "w");
        $fdisplay(f, "# ab yzw");
        ones = 0; zeros = 0;
        for (i = 0; i < 4; i = i + 1) begin
            {a, b} = i[1:0];
            #10;
            $fdisplay(f, "%b%b %b%b%b", a, b, y, z, w);
            if (y !== (a & b)) begin
                $display("FAIL - y is not a & b at row %0d", i);
                $fatal(1);
            end
            if (z !== 1'b0) begin
                $display("FAIL - z is not constant 0 at row %0d", i);
                $fatal(1);
            end
            if (w !== 1'b1) begin
                $display("FAIL - w is not constant 1 at row %0d", i);
                $fatal(1);
            end
            ones = ones + (y === 1'b1);
            zeros = zeros + (y === 1'b0);
        end
        $fclose(f);
        // A table where the only informative column is constant guards nothing:
        // `y` must actually change, or the constants could be anything.
        if (ones == 0 || zeros == 0) begin
            $display("FAIL - y never changes; the table cannot detect a stuck pin");
            $fatal(1);
        end
        $display("PASS - 4 rows, y toggles, z held 0, w held 1");
        $finish;
    end
endmodule
