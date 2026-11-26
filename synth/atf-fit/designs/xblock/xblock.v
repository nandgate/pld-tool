// xblock - buried register whose feedback must route into TWO blocks (10b).
// Same structure as buriedff, but y and z are pinned into different logic
// blocks (A and D), so q's MC_FB feedback has to reach both -- exercising the
// globally-connected UIM under real cross-block placement.
module xblock(input clk, input a, input b, output y, output z);
    reg q;
    always @(posedge clk) q <= a;
    assign y = q & b;
    assign z = q | b;
endmodule
