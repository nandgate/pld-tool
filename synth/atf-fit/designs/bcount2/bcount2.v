// bcount2 - a 2-bit binary counter whose bits are BURIED, driving a pinned
// one-hot decode (10d). cnt[0],cnt[1] have no pins; each decode output reads
// both via MC_FB, and cnt[1]'s next-state reads cnt[0] -> genuine multi-buried-
// node placement + inter-node feedback. Written XOR-free at the SOP level (each
// next-state is a small sum-of-products; no macrocell-XOR needed -- that is #9).
module bcount2(input clk, output y0, output y1, output y2, output y3);
    reg [1:0] cnt;
    always @(posedge clk) cnt <= cnt + 2'd1;
    assign y0 = (cnt == 2'd0);
    assign y1 = (cnt == 2'd1);
    assign y2 = (cnt == 2'd2);
    assign y3 = (cnt == 2'd3);
endmodule
