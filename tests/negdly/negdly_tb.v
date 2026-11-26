// negdly_tb - the same ordered TRACE negclk drives, with G/H/I held at 0, written
// to build/negdly.truth for `make test`. Expectations come from
// the RTL, never from the fuse map.
//
// Column order matches negdly.pins: driven CLK,RSTn,D,G,H,I then outputs Q,S.
//
// THE TRACE MUST BE A CLOSED LOOP. minipro plays the whole vector list TWICE
// (once pulled up, once pulled down) inside one powered transaction, so register
// state carries from the end of the first pass into the start of the second, and
// `--repeat` stacks more copies on top. This runs the sequence twice and requires
// the two passes to agree, so the property is proved rather than assumed.
//
// THREE checks, because this design's premise is that it changed the TIMING and
// nothing else:
//   1. closed loop, as above;
//   2. DISCRIMINATING - a posedge reference must diverge, or the test cannot
//      tell a negedge build from a posedge one;
//   3. TRANSPARENT - a plain two-stage negedge shift (what negclk is) must
//      produce the IDENTICAL trace. If the inserted level changed the function,
//      any hardware difference would mean nothing.
`timescale 1ns/1ps
module negdly_tb;
    localparam NSTEP = 12;
    reg CLK, RSTn, D, G, H, I;
    wire Q, S;
    integer f, i, pass, edges, discriminating;
    reg pQ, pS;                       // posedge reference, same stimulus
    reg rQ, rS;                       // negclk reference: plain two-stage shift
    reg [1:0] first [0:NSTEP-1];
    reg [2:0] stim [0:NSTEP-1];

    initial begin
        stim[0]  = 3'b000;   // CLK=0 RSTn=0 D=0 : clear asserted (loop anchor)
        stim[1]  = 3'b010;   // release the clear
        stim[2]  = 3'b110;   // rising edge, D=0
        stim[3]  = 3'b111;   // D goes high WHILE CLK is high
        stim[4]  = 3'b011;   // FALLING edge -> negedge captures D=1
        stim[5]  = 3'b110;   // rising edge, D back to 0 (negedge ignores it)
        stim[6]  = 3'b010;   // FALLING edge -> Q<=0, S<=1 (the shift moves)
        stim[7]  = 3'b110;   // rising edge
        stim[8]  = 3'b010;   // FALLING edge -> Q<=0, S<=0
        stim[9]  = 3'b111;   // D high again, CLK high
        stim[10] = 3'b011;   // FALLING edge -> Q<=1
        stim[11] = 3'b000;   // clear asserted again: back to the anchor state
    end

    negdly dut (.CLK(CLK), .RSTn(RSTn), .D(D),
                .G(G), .H(H), .I(I), .Q(Q), .S(S));

    always @(posedge CLK or negedge RSTn)
        if (!RSTn) begin pQ <= 1'b0; pS <= 1'b0; end
        else       begin pQ <= D;    pS <= pQ;   end

    always @(negedge CLK or negedge RSTn)
        if (!RSTn) begin rQ <= 1'b0; rS <= 1'b0; end
        else       begin rQ <= D;    rS <= rQ;   end

    initial begin
        $dumpfile("negdly.vcd");
        $dumpvars(0, negdly_tb);
        f = $fopen("negdly.truth", "w");
        $fdisplay(f, "# CLK RSTn D G H I  Q S   (ORDERED TRACE - rows are not independent)");
        edges = 0; discriminating = 0;
        {G, H, I} = 3'b000;            // held 0 for the whole trace: Qd == Q
        for (pass = 0; pass < 2; pass = pass + 1) begin
            for (i = 0; i < NSTEP; i = i + 1) begin
                {CLK, RSTn, D} = stim[i];
                #10;
                if ({rQ, rS} !== {Q, S}) begin
                    $display("FAIL - step %0d: inserted level CHANGED THE FUNCTION -- ",
                             i);
                    $display("       negclk reference Q,S=%b%b but negdly gives %b%b",
                             rQ, rS, Q, S);
                    $fatal(1);
                end
                if (pass == 0) begin
                    $fdisplay(f, "%b%b%b%b%b%b %b%b", CLK, RSTn, D, G, H, I, Q, S);
                    first[i] = {Q, S};
                    if (i > 0 && stim[i-1][2] === 1'b1 && CLK === 1'b0)
                        edges = edges + 1;
                    if ({pQ, pS} !== {Q, S})
                        discriminating = discriminating + 1;
                end else begin
                    if (first[i] !== {Q, S}) begin
                        $display("FAIL - step %0d differs between passes: %b vs %b",
                                 i, first[i], {Q, S});
                        $fatal(1);
                    end
                end
            end
        end
        $fclose(f);
        if (edges == 0)          $fatal(1, "no falling edge in the trace");
        if (discriminating == 0) $fatal(1, "no step distinguishes the two edges");
        $display("PASS - %0d steps, closed loop verified, %0d falling edges, %0d discriminating,",
                 NSTEP, edges, discriminating);
        $display("       and the trace is IDENTICAL to a plain two-stage negedge shift.");
        $finish;
    end
endmodule
