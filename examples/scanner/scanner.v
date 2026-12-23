// scanner - one lit LED sweeping back and forth along eight, at a speed set by
// a knob.
//
// The knob is variable_blinky's: a potentiometer charging a capacitor, timed
// on one pin. One tick of the knob:
//   - discharge: the pin drives low for 256 clocks, emptying the capacitor
//   - charge:    the pin lets go, and the pot charges the capacitor until the
//                pin reads high; turning the pot up makes this take longer
// The light moves one LED every 64 ticks:
//   led[0] -> led[7], then back to led[0], and again.
module scanner (
    input  wire       clk,     // 4 MHz
    input  wire       rst_n,   // reset, active low
    inout  wire       knob,    // the capacitor
    output reg  [7:0] led      // high = LED on
);

    // ---- the knob ----------------------------------------------------------
    reg       charging;  // 1: the pin is released and the capacitor charging
    reg [7:0] dump;      // counts the discharge clocks
    reg [1:0] seen;      // the knob pin, synchronised to clk
    reg [5:0] ticks;     // counts the ticks between steps
    reg       step;      // 1 for one clock every 64 ticks

    assign knob = charging ? 1'bz : 1'b0;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            charging <= 1'b0;
            dump     <= 8'd0;
            seen     <= 2'b00;
            ticks    <= 6'd0;
            step     <= 1'b0;
        end else begin
            seen <= {seen[0], knob};
            step <= 1'b0;
            if (!charging) begin
                dump <= dump + 8'd1;
                if (dump == 8'd255)
                    charging <= 1'b1;
            end else if (seen[1]) begin
                charging <= 1'b0;
                ticks    <= ticks + 6'd1;
                if (ticks == 6'd63)
                    step <= 1'b1;
            end
        end
    end

    // ---- the light ---------------------------------------------------------
    reg up;              // 1: moving towards led[7]

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            led <= 8'b0000_0001;
            up  <= 1'b1;
        end else if (step) begin
            if (up) begin
                led <= {led[6:0], 1'b0};
                if (led[6])
                    up <= 1'b0;      // led[7] is next: turn round after it
            end else begin
                led <= {1'b0, led[7:1]};
                if (led[1])
                    up <= 1'b1;      // led[0] is next: turn round after it
            end
        end
    end

endmodule
