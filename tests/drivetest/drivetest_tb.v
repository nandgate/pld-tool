`timescale 1ns/1ps
module drivetest_tb;
    reg A, B; wire Y0,Y1,Y2,Y3,Y4,Y5; integer f, i;
    drivetest dut(.A(A),.B(B),.Y0(Y0),.Y1(Y1),.Y2(Y2),.Y3(Y3),.Y4(Y4),.Y5(Y5));
    initial begin
        $dumpfile("drivetest.vcd"); $dumpvars(0, drivetest_tb);
        f = $fopen("drivetest.truth","w");
        $fdisplay(f, "# AB YYYYYY");
        for (i = 0; i < 4; i = i + 1) begin
            {A,B} = i[1:0]; #10;
            $fdisplay(f, "%b%b %b%b%b%b%b%b", A,B,Y0,Y1,Y2,Y3,Y4,Y5);
            $display("  A=%b B=%b -> %b%b%b%b%b%b", A,B,Y0,Y1,Y2,Y3,Y4,Y5);
        end
        $fclose(f); $finish;
    end
endmodule
