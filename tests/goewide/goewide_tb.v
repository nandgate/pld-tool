// goewide_tb - golden table for goewide, written to build/goewide.truth for
// `synth/atf15xx/logicic.py`.
//
// FORMAT: `<A><B><C> <Y0><Y1><Y2><Y3>`, columns named by the ORDER of the rows
// in goewide.pins. Combinational -- all 8 input combinations, order
// irrelevant, no `--sequential`.
//
// The enable is `A | B`, an OR, which is the point of the design: an output
// enable is one product term, so an OR-shaped enable cannot sit on PT5.
// With A = B = 0 every output must be high-Z, and on the socket a `z` is a
// real expectation (minipro reads the pin pulled up and pulled down).

`timescale 1ns/1ps

module goewide_tb;

    reg  A, B, C;
    wire Y0, Y1, Y2, Y3;
    integer f, i, floated, bad;
    reg [3:0] want;

    goewide dut (
        .A(A), .B(B), .C(C),
        .Y0(Y0), .Y1(Y1), .Y2(Y2), .Y3(Y3)
    );

    initial begin
        $dumpfile("goewide.vcd");
        $dumpvars(0, goewide_tb);

        f = $fopen("goewide.truth", "w");
        $fdisplay(f, "# A,B,C  Y0,Y1,Y2,Y3   (z = high-Z, a real Z expectation)");

        floated = 0;
        bad = 0;
        for (i = 0; i < 8; i = i + 1) begin
            {A, B, C} = i[2:0];
            #10;
            $fdisplay(f, "%b%b%b %b%b%b%b", A, B, C, Y0, Y1, Y2, Y3);
            // An independent statement of the design: enabled when A or B,
            // then Y0 = C, Y1 = A&C, Y2 = B&C, Y3 = A^C.
            if (A | B) begin
                want = {C, A & C, B & C, A ^ C};
                if ({Y0, Y1, Y2, Y3} !== want) begin
                    $display("FAIL - A=%b B=%b C=%b reads %b, want %b",
                             A, B, C, {Y0, Y1, Y2, Y3}, want);
                    bad = bad + 1;
                end
            end else begin
                if ({Y0, Y1, Y2, Y3} !== 4'bzzzz) begin
                    $display("FAIL - A=B=0 but reads %b, not zzzz", {Y0, Y1, Y2, Y3});
                    bad = bad + 1;
                end
                floated = floated + 1;
            end
        end
        $fclose(f);

        if (bad != 0 || floated != 2) begin
            $display("FAIL - %0d wrong rows, %0d disabled rows (want 2)", bad, floated);
            $fatal(1);
        end
        $display("PASS - 8 rows, 2 of them all high-Z -> build/goewide.truth");
        $finish;
    end

endmodule
