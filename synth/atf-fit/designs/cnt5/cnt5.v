// cnt5 — cnt4 plus a strap latch: the load value is selected by a register
// CLOCKED BY THE RESET PIN (`always @(posedge RSTn)`), exactly as
// `tests/spichip` derives `half_period` from `div_strap`.

module cnt5 (
    input  wire       CLK,
    input  wire       RSTn,
    input  wire       load,
    input  wire       s0,
    input  wire       s1,
    output reg  [4:0] q
);
    reg [1:0] strap;
    always @(posedge RSTn)
        strap <= {s1, s0};

    wire [4:0] period = strap == 2'b00 ? 5'd3
                      : strap == 2'b01 ? 5'd7
                      : strap == 2'b10 ? 5'd15
                                       : 5'd31;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn)       q <= 5'd0;
        else if (load)   q <= period;
        else if (q != 0) q <= q - 5'd1;
    end
endmodule
