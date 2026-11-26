// buriedff - a buried register feeding two outputs (10a, revised).
// q is a D-FF with no package pin: its Q drives no pad, only feeds the array
// (via MC_FB) into two combinational outputs. Exercises buried-node placement,
// inter-consumer MC_FB feedback, and buried-register config. A register cannot
// be duplicated away by synthesis, so it is a reliable first buried node
// (unlike a combinational cone, which 2-level SOP dissolves).
module buriedff(input clk, input a, input b, output y, output z);
    reg q;
    always @(posedge clk) q <= a;
    assign y = q & b;
    assign z = q | b;
endmodule
