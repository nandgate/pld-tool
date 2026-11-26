// cnten - registers that HOLD under a clock enable.
//
// The macrocell's per-cell CLOCK ENABLE on PT4 (`pt4_func=ce`,
// `pt4_mux=clk_ce`): the registers capture only while EN is high, and the
// holding is done by the fabric rather than by logic in the D cone.
//
// It carries BOTH sides of the packer's choice, deliberately, because the
// packer makes a different decision for each:
//
//   SHIFT REGISTER (Q0..Q3) - takes the PT4 clock enable. Its D is
//       `EN ? sr[k-1] : sr[k]`, two product terms, the second existing only to
//       say "hold". Moving EN to PT4 deletes it: 2 terms become 1.
//
//   COUNTER (C0..C2) - does NOT take it. A counter bit packs as an XOR
//       self-toggle whose cover is the toggle condition S, and folding the
//       enable in gives S_folded = EN·S: the SAME number of product terms,
//       just with EN ANDed into each cube. There is nothing to win, so the
//       packer declines and the enable stays in the cone.
//
// So a working part must show BOTH holding correctly on the same EN. If only
// the counter holds, the PT4 enable is not engaging (the register would be
// free-running and the shift bits would keep shifting through EN=0). If only
// the shift register holds, the folded enable regressed.

module cnten (
    input  wire CLK,
    input  wire RSTn,
    input  wire EN,
    input  wire DIN,
    output wire Q0,
    output wire Q1,
    output wire Q2,
    output wire Q3,
    output wire C0,
    output wire C1,
    output wire C2
);

    reg [3:0] sr;
    reg [2:0] cnt;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) begin
            sr  <= 4'd0;
            cnt <= 3'd0;
        end else if (EN) begin
            sr  <= {sr[2:0], DIN};
            cnt <= cnt + 3'd1;
        end
    end

    assign Q0 = sr[0];
    assign Q1 = sr[1];
    assign Q2 = sr[2];
    assign Q3 = sr[3];
    assign C0 = cnt[0];
    assign C1 = cnt[1];
    assign C2 = cnt[2];

endmodule
