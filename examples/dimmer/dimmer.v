// dimmer - an LED whose brightness is set by a knob.
//
// The LED is switched on and off 62 500 times a second, too fast for the eye
// to see: it sees the average. The knob sets how much of each cycle the LED is
// on, and so how bright it looks. This is pulse-width modulation (PWM).
//
// The knob is a potentiometer charging a capacitor, measured as in bargraph:
//   - discharge: the pin drives low for 256 clocks, emptying the capacitor
//   - charge:    the pin lets go, and the pot charges the capacitor until the
//                pin reads high. Every STEP clocks of charging is one more
//                level, up to 63.
//
// The PWM cycle is 64 clocks. The LED is on for the first `level` of them:
//   level 0:  always off
//   level 63: on for 63 clocks of every 64
module dimmer (
    input  wire clk,     // 4 MHz
    input  wire rst_n,   // reset, active low
    inout  wire knob,    // the capacitor
    output reg  led      // high = LED on
);

    // Clocks of charge per level: about 44 us. 63 STEPs should be a little
    // less than the charge time with the pot turned fully up, so the LED is at
    // full brightness near the end of the knob's turn. That time depends on
    // the pin's switching voltage and the parts' tolerances: adjust STEP to
    // suit.
    localparam STEP = 175;

    // ---- measuring the knob -------------------------------------------------
    reg       charging;  // 1: the pin is released and the capacitor charging
    reg [7:0] timer;     // discharging: counts 256 clocks; charging: one STEP
    reg [1:0] seen;      // the knob pin, synchronised to clk
    reg [5:0] count;     // STEPs of charge so far, stopping at 63
    reg [5:0] level;     // the last measurement, 0 to 63

    assign knob = charging ? 1'bz : 1'b0;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            charging <= 1'b0;
            timer    <= 8'd0;
            seen     <= 2'b00;
            count    <= 6'd0;
            level    <= 6'd0;
        end else begin
            seen <= {seen[0], knob};
            if (!charging) begin
                timer <= timer + 8'd1;
                if (timer == 8'd255) begin   // wraps to 0 for the charge
                    charging <= 1'b1;
                    count    <= 6'd0;
                end
            end else if (seen[1]) begin
                charging <= 1'b0;          // charged: use the measurement
                level    <= count;
                timer    <= 8'd0;
            end else if (timer == STEP - 1) begin
                timer <= 8'd0;
                if (count != 6'd63)
                    count <= count + 6'd1;
            end else begin
                timer <= timer + 8'd1;
            end
        end
    end

    // ---- PWM ----------------------------------------------------------------
    reg [5:0] phase;     // the clock within the 64-clock cycle
    reg [5:0] left;      // clocks the LED has still to be on in this cycle

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            phase <= 6'd0;
            left  <= 6'd0;
            led   <= 1'b0;
        end else begin
            phase <= phase + 6'd1;
            if (phase == 6'd63) begin      // a cycle starts
                left <= level;
                led  <= level != 6'd0;
            end else if (left != 6'd0) begin
                left <= left - 6'd1;
                if (left == 6'd1)
                    led <= 1'b0;           // its `level` clocks are up
            end
        end
    end

endmodule
