// burcnt - a BURIED loadable down-counter.
//
// `tests/divcnt` with one variable changed: the counter bits are not brought out
// to any pin, so they sit in buried macrocells and are read back through the
// array by other cones. The host watches the FSM plus two signals derived from
// the buried counter:
//
//   TICK  registered, pulses on the reload
//   ZERO  combinational, (cnt == 0) - a cone that READS the buried bits
//
// The periods are odd on purpose (9 and 21, both needing all five bits). A dead
// low bit cannot hide behind them: counting 9,8,..,0 with cnt[0] stuck low
// becomes 8,8,.. and the reload cadence changes, which TICK and ZERO both show.

module burcnt (
    input  wire CLK,
    input  wire RSTn,
    input  wire START,
    input  wire SEL,
    output wire S0,
    output wire S1,
    output wire TICK,
    output wire ZERO
);

    localparam [1:0] S_IDLE = 2'd0;
    localparam [1:0] S_LOW  = 2'd1;
    localparam [1:0] S_HIGH = 2'd2;
    // 2'd3 unreachable - S0 & S1 is a don't-care for every reachable state.

    // 21 = 5'b10101, 9 = 5'b01001: both odd, both need bit 4, so no bit of the
    // counter is dead weight that yosys could optimise away.
    wire [4:0] period = SEL ? 5'd21 : 5'd9;

    reg [1:0] state;
    reg [4:0] cnt;      // BURIED - never reaches a pin
    reg       tick;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) begin
            state <= S_IDLE;
            cnt   <= 5'd0;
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
                    if (cnt == 5'd0) begin
                        cnt   <= period;
                        tick  <= 1'b1;
                        state <= S_HIGH;
                    end else begin
                        cnt <= cnt - 5'd1;
                    end
                end
                S_HIGH: begin
                    if (cnt == 5'd0) begin
                        cnt   <= period;
                        tick  <= 1'b1;
                        state <= S_LOW;
                    end else begin
                        cnt <= cnt - 5'd1;
                    end
                end
                default: state <= S_IDLE;
            endcase
        end
    end

    assign S0   = state[0];
    assign S1   = state[1];
    assign TICK = tick;
    assign ZERO = (cnt == 5'd0);   // combinational cone reading the buried bits

endmodule
