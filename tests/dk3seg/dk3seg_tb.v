// dk3seg_tb - self-checking testbench for dk3seg, the active-low 7-segment design.
//
// The oracle is a table of the eight ACTIVE-LOW pin patterns written out
// independently in this file. The DUT stores the glyphs active-HIGH and
// inverts on the way to the pins; this file stores the complementary form
// directly, so agreement means the inversion is real. Reading the expectation
// out of `dut.seg` would prove only that the assigns are connected.
//
// All 16 digits are walked exhaustively on an 8-bit instance. The fitted
// 23-bit instance is then run far enough to confirm the digit really is
// cnt[22:19] and the DOT really is cnt[18].

`timescale 1ns/1ps

module dk3seg_tb;

    localparam W_FULL = 23;
    localparam W_TINY = 8;
    localparam CYCLES = (1 << 21);          // 4 digit steps at the fitted width

    reg clk = 0, rstn = 1;
    wire fa, fb, fc, fd, fe, ff, fg, fdp;   // fitted width
    wire ta, tb, tc, td, te, tf, tg, tdp;   // tiny

    integer errors = 0, i, fh;
    reg [W_FULL-1:0] ref_full;
    reg [W_TINY-1:0] ref_tiny;
    reg [15:0] seen;
    reg [6:0]  want;

    dk3seg #(.WIDTH(W_FULL)) dut
        (.CLK(clk), .RSTn(rstn), .SEGA(fa), .SEGB(fb), .SEGC(fc), .SEGD(fd),
         .SEGE(fe), .SEGF(ff), .SEGG(fg), .SEGDP(fdp));
    dk3seg #(.WIDTH(W_TINY)) tiny
        (.CLK(clk), .RSTn(rstn), .SEGA(ta), .SEGB(tb), .SEGC(tc), .SEGD(td),
         .SEGE(te), .SEGF(tf), .SEGG(tg), .SEGDP(tdp));

    // ACTIVE-LOW {A,B,C,D,E,F,G}: 0 = segment lit. Written out here, not
    // derived from the DUT.
    function [6:0] lowpat(input [3:0] d);
        case (d)
            4'h0: lowpat = 7'b0000001;
            4'h1: lowpat = 7'b1001111;
            4'h2: lowpat = 7'b0010010;
            4'h3: lowpat = 7'b0000110;
            4'h4: lowpat = 7'b1001100;
            4'h5: lowpat = 7'b0100100;
            4'h6: lowpat = 7'b0100000;
            4'h7: lowpat = 7'b0001111;
            4'h8: lowpat = 7'b0000000;
            4'h9: lowpat = 7'b0000100;
            4'ha: lowpat = 7'b0001000;
            4'hb: lowpat = 7'b1100000;
            4'hc: lowpat = 7'b0110001;
            4'hd: lowpat = 7'b1000010;
            4'he: lowpat = 7'b0110000;
            4'hf: lowpat = 7'b0111000;
        endcase
    endfunction

    task tick;
        begin
            clk = 1; #1;
            ref_full = ref_full + 1;
            ref_tiny = ref_tiny + 1;
            clk = 0; #1;
        end
    endtask

    initial begin
        $dumpfile("dk3seg.vcd");
        $dumpvars(1, dk3seg_tb);
        fh = $fopen("dk3seg.expect", "w");
        $fwrite(fh, "# digit  ABCDEFG (active low, 0 = lit)  DP\n");

        rstn = 0; #2; rstn = 1; #1;
        ref_full = 0; ref_tiny = 0;
        seen = 16'h0000;

        // ---- all 16 glyphs, exhaustively, on the tiny instance ------------
        for (i = 0; i < (1 << W_TINY); i = i + 1) begin
            tick;
            want = lowpat(ref_tiny[W_TINY-1 -: 4]);
            if ({ta, tb, tc, td, te, tf, tg} !== want) begin
                if (errors < 8)
                    $display("FAIL digit %h: pins %b expected %b",
                             ref_tiny[W_TINY-1 -: 4],
                             {ta, tb, tc, td, te, tf, tg}, want);
                errors = errors + 1;
            end
            if (tdp !== ~ref_tiny[W_TINY-5]) begin
                if (errors < 8)
                    $display("FAIL DP at %0d: %b expected %b",
                             i, tdp, ~ref_tiny[W_TINY-5]);
                errors = errors + 1;
            end
            if (!seen[ref_tiny[W_TINY-1 -: 4]]) begin
                $fwrite(fh, "%h  %b  %b\n", ref_tiny[W_TINY-1 -: 4], want,
                        ~ref_tiny[W_TINY-5]);
                seen = seen | (16'd1 << ref_tiny[W_TINY-1 -: 4]);
            end
        end
        if (seen !== 16'hffff) begin
            $display("FAIL: only %h of the 16 digits occurred", seen);
            errors = errors + 1;
        end

        // ---- the fitted width: is the digit really cnt[22:19]? ------------
        for (i = 0; i < CYCLES; i = i + 1) begin
            tick;
            want = lowpat(ref_full[W_FULL-1 -: 4]);
            if ({fa, fb, fc, fd, fe, ff, fg} !== want) begin
                if (errors < 8)
                    $display("FAIL full cycle %0d: pins %b expected %b",
                             i, {fa, fb, fc, fd, fe, ff, fg}, want);
                errors = errors + 1;
            end
            if (fdp !== ~ref_full[W_FULL-5]) begin
                if (errors < 8)
                    $display("FAIL full DP cycle %0d", i);
                errors = errors + 1;
            end
        end

        $fclose(fh);
        if (errors == 0)
            $display("PASS - 16/16 glyphs active-low, %0d cycles at the fitted width",
                     CYCLES);
        else begin
            $display("FAIL - %0d mismatch(es)", errors);
            $fatal(1);
        end
        $finish;
    end

endmodule
