// ptce - a shift register with a CLOCK ENABLE: the minimal DUT for the
// macrocell's real per-cell enable on PT4 (`pt4_func=ce`, `pt4_mux=clk_ce`).
//
// A shift register, NOT a counter, and that is the point. A counter bit packs as
// an XOR self-toggle whose cover is the toggle condition S, and folding an
// enable in gives S_folded = EN·S — the SAME number of product terms, just with
// EN ANDed into each. So an enabled counter shows no gain and cannot gate the
// feature. A shift register has no toggle encoding: each bit's D is
// `en ? sr[k-1] : sr[k]`, two product terms, of which the second exists ONLY to
// express "hold". Moving `en` onto PT4 deletes it — 2 terms becomes 1.
//
// `en` is a plain input pin, so the enable is ONE literal: the simplest shape
// PT4 can carry.

module ptce(input clk, input rstn, input en, input din, output [3:0] q);
    reg [3:0] sr;
    always @(posedge clk or negedge rstn) begin
        if (!rstn)   sr <= 4'd0;
        else if (en) sr <= {sr[2:0], din};
    end
    assign q = sr;
endmodule
