// The motivating case: a 1-to-4 addressable latch. sel picks which register
// captures d on the clock; the others hold. Each q[i] = sel==i ? d : q[i] — the
// clock-enable folds into the D cone as a Q-feedback hold term.
module demux_latch (input wire clk, input wire [1:0] sel, input wire d,
                    output reg [3:0] q);
    always @(posedge clk)
        case (sel)
            2'd0: q[0] <= d;
            2'd1: q[1] <= d;
            2'd2: q[2] <= d;
            2'd3: q[3] <= d;
        endcase
endmodule
