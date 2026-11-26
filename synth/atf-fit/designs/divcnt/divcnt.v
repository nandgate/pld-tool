// divcnt - loadable down-counter gated by a 3-state FSM.
//
// The shape of `tests/spichip`'s `div_cnt`, reduced to the smallest thing that
// keeps an UNREACHABLE state:
//
//   state is 2 bits with THREE reachable encodings (0,1,2). Encoding 3 never
//   occurs, so `state[0] & state[1]` is a don't-care for every reachable
//   input. A packer that folds don't-cares into a cover without keeping them
//   don't-care can produce a term that is trivially satisfied, and the counter
//   bit it gates dies (`cnt[0]` stuck at 0).
//
// Everything else mirrors `div_cnt`: a period chosen by a strap (SEL, like
// half_period), loaded on entry, decremented every clock, and RELOADED at zero
// while the FSM flips between its two active states.
//
//   CLK  = TQFP 40 (GCLK2), host-stepped
//   RSTn = TQFP 39 (CLR)
//   START= TQFP 38
//   SEL  = TQFP 2
//
// Outputs are plain, NOT tri-state, and that is deliberate: `test_pack_equiv`
// skips designs whose outputs are all tri-state, so a tri-state version would
// get no pack-vs-netlist coverage at all - which is exactly the coverage this
// design exists to provide.
//
// SCALAR ports throughout, to dodge the EDIF bus reversal.

module divcnt (
    input  wire CLK,
    input  wire RSTn,
    input  wire START,
    input  wire SEL,
    output wire S0,
    output wire S1,
    output wire C0,
    output wire C1,
    output wire C2,
    output wire TICK
);

    localparam [1:0] S_IDLE = 2'd0;
    localparam [1:0] S_LOW  = 2'd1;
    localparam [1:0] S_HIGH = 2'd2;
    // 2'd3 is unreachable - see the header.

    wire [2:0] period = SEL ? 3'd5 : 3'd2;

    reg [1:0] state;
    reg [2:0] cnt;
    reg       tick;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) begin
            state <= S_IDLE;
            cnt   <= 3'd0;
            tick  <= 1'b0;
        end else begin
            tick <= 1'b0;
            case (state)
                S_IDLE: begin
                    if (START) begin
                        cnt   <= period;
                        state <= S_LOW;
                    end
                end
                S_LOW: begin
                    if (cnt == 3'd0) begin
                        cnt   <= period;
                        tick  <= 1'b1;
                        state <= S_HIGH;
                    end else begin
                        cnt <= cnt - 3'd1;
                    end
                end
                S_HIGH: begin
                    if (cnt == 3'd0) begin
                        cnt   <= period;
                        tick  <= 1'b1;
                        state <= S_LOW;
                    end else begin
                        cnt <= cnt - 3'd1;
                    end
                end
                default: state <= S_IDLE;
            endcase
        end
    end

    assign S0   = state[0];
    assign S1   = state[1];
    assign C0   = cnt[0];
    assign C1   = cnt[1];
    assign C2   = cnt[2];
    assign TICK = tick;

endmodule
