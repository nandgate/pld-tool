// negauto_tb - drives an ordered TRACE (not a truth table) and writes it to
// build/negauto.truth for `make test`. Expectations come from the
// RTL, never from the fuse map.
//
// Column order matches negauto.pins: driven CLK,RSTn,D then outputs Q,S.
//
// THE TRACE MUST BE A CLOSED LOOP. minipro plays the whole vector list TWICE
// (once with the socket pulled up, once pulled down) inside one powered
// transaction, so register state carries from the end of the first pass into the
// start of the second — and `--repeat` stacks more copies on top. If the trace
// did not return to its starting state, the second pass would check the right
// outputs against the wrong state. This runs the sequence TWICE and requires the
// two passes to agree, so the property is proved here rather than assumed.
`timescale 1ns/1ps
module negauto_tb;
    reg CLK, RSTn, D;
    wire Q, S;
    integer f, i, pass, edges, discriminating;
    reg pQ, pS;                       // a POSEDGE reference, same stimulus
    reg [1:0] first [0:NSTEP-1];

    // CLK, RSTn, D per step. The point of the design is that D changes while CLK is
    // HIGH, so the value captured on the falling edge is NOT the value a rising
    // edge would have captured — and the posedge reference above proves the two
    // traces really do diverge rather than leaving it as an argument.
    localparam NSTEP = 12;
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

    negauto dut (.CLK(CLK), .RSTn(RSTn), .D(D), .Q(Q), .S(S));

    // The discriminator: run the wrong-edge design alongside and require the
    // two traces to actually diverge. If they never do, this test cannot tell a
    // posedge build from a negedge one and proves nothing.
    always @(posedge CLK or negedge RSTn)
        if (!RSTn) begin
            pQ <= 1'b0;
            pS <= 1'b0;
        end else begin
            pQ <= D;
            pS <= pQ;
        end

    initial begin
        $dumpfile("negauto.vcd");
        $dumpvars(0, negauto_tb);
        f = $fopen("negauto.truth", "w");
        $fdisplay(f, "# CLK RSTn D  Q S   (ORDERED TRACE - rows are not independent)");
        edges = 0; discriminating = 0;
        for (pass = 0; pass < 2; pass = pass + 1) begin
            for (i = 0; i < NSTEP; i = i + 1) begin
                {CLK, RSTn, D} = stim[i];
                #10;
                if (pass == 0) begin
                    $fdisplay(f, "%b%b%b %b%b", CLK, RSTn, D, Q, S);
                    first[i] = {Q, S};
                    if (i > 0 && stim[i-1][2] === 1'b1 && CLK === 1'b0)
                        edges = edges + 1;
                    if ({pQ, pS} !== {Q, S})
                        discriminating = discriminating + 1;
                end else begin
                    // THE CLOSED-LOOP PROOF: pass 2 starts from the state pass 1
                    // left behind. If the outputs differ, the trace is not safe
                    // to repeat and the TL866's two-pass run would mis-check it.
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
        $display("PASS - %0d steps, closed loop verified, %0d falling edges, %0d discriminating",
                 NSTEP, edges, discriminating);
        $finish;
    end
endmodule
