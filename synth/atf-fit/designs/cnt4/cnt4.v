// cnt4 — minimal load-and-decrement counter, the shape of `tests/spichip`'s
// `div_cnt`.
//
// Exists to VALIDATE `test_pack_equiv.py` on something small and to be a minimal
// reproducer if the packer mishandles this construct. Plain (non-tri-state)
// outputs on purpose: the gate compares ports, and breakout_test's are all
// tri-state so it cannot serve as the known-good design.
//
//   load -> q <= period   (a constant chosen by a strap, like half_period)
//   else -> q <= q - 1    (down-count, stopping at 0)

module cnt4 (
    input  wire       CLK,
    input  wire       RSTn,
    input  wire       load,
    input  wire       sel,
    output reg  [3:0] q
);
    wire [3:0] period = sel ? 4'd7 : 4'd3;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn)        q <= 4'd0;
        else if (load)    q <= period;
        else if (q != 0)  q <= q - 4'd1;
    end
endmodule
