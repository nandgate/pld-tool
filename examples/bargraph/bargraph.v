// bargraph - eight LEDs showing the position of a knob, as a bar or a dot.
//
// The knob is a potentiometer charging a capacitor, timed on one pin. One
// measurement:
//   - discharge: the pin drives low for 256 clocks, emptying the capacitor
//   - charge:    the pin lets go, and the pot charges the capacitor until the
//                pin reads high. Every STEP clocks of charging is one more
//                LED, up to eight.
// The charge time grows in proportion to the pot's resistance, so the level
// follows the knob's position.
//
// `bar` picks how the level is shown:
//   bar = 1: every LED up to the level is lit
//   bar = 0: only the LED at the level is lit
// At level 0 no LED is lit.
module bargraph (
    input  wire       clk,     // 4 MHz
    input  wire       rst_n,   // reset, active low
    inout  wire       knob,    // the capacitor
    input  wire       bar,     // 1 = bar, 0 = dot
    output reg  [7:0] led      // high = LED on
);

    // Clocks of charge per LED: 350 us. Eight STEPs should be a little less
    // than the charge time with the pot turned fully up, so the top LED lights
    // near the end of the knob's turn. That time depends on the pin's switching
    // voltage and the parts' tolerances: adjust STEP to suit.
    localparam STEP = 1400;

    reg        charging;  // 1: the pin is released and the capacitor charging
    reg  [7:0] dump;      // counts the discharge clocks
    reg  [1:0] seen;      // the knob pin, synchronised to clk
    reg [10:0] sub;       // counts the clocks of one STEP
    reg  [3:0] count;     // STEPs of charge so far, stopping at 8
    reg  [3:0] level;     // the last measurement, 0 to 8

    assign knob = charging ? 1'bz : 1'b0;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            charging <= 1'b0;
            dump     <= 8'd0;
            seen     <= 2'b00;
            sub      <= 11'd0;
            count    <= 4'd0;
            level    <= 4'd0;
        end else begin
            seen <= {seen[0], knob};
            if (!charging) begin
                dump <= dump + 8'd1;
                if (dump == 8'd255) begin
                    charging <= 1'b1;
                    sub      <= 11'd0;
                    count    <= 4'd0;
                end
            end else if (seen[1]) begin
                charging <= 1'b0;          // charged: show the measurement
                level    <= count;
            end else if (sub == STEP - 1) begin
                sub <= 11'd0;
                if (count != 4'd8)
                    count <= count + 4'd1;
            end else begin
                sub <= sub + 11'd1;
            end
        end
    end

    integer i;
    always @* begin
        for (i = 0; i < 8; i = i + 1)
            led[i] = bar ? (level > i) : (level == i + 1);
    end

endmodule
