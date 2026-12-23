// variable_blinky - an LED that blinks at a rate set by a knob.
//
// The knob is a potentiometer charging a capacitor, timed on one pin
// (README.md has the wiring). One tick of the knob:
//   - discharge: the pin drives low for 256 clocks, emptying the capacitor
//   - charge:    the pin lets go, and the pot charges the capacitor until the
//                pin reads high; turning the pot up makes this take longer
// The LED changes state every 128 ticks.
//
// The pin's input has no hysteresis, so it may chatter while the capacitor
// passes the threshold. Only the first high reading counts: the design is
// discharging again by the time any chatter could be seen.
module variable_blinky (
    input  wire clk,     // 4 MHz
    input  wire rst_n,   // reset, active low
    inout  wire knob,    // the capacitor
    output reg  led      // high = LED on
);

    reg       charging;  // 1: the pin is released and the capacitor charging
    reg [7:0] dump;      // counts the discharge clocks
    reg [1:0] seen;      // the knob pin, synchronised to clk
    reg [6:0] ticks;     // counts the ticks between LED changes

    assign knob = charging ? 1'bz : 1'b0;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            charging <= 1'b0;
            dump     <= 8'd0;
            seen     <= 2'b00;
            ticks    <= 7'd0;
            led      <= 1'b0;
        end else begin
            seen <= {seen[0], knob};
            if (!charging) begin
                dump <= dump + 8'd1;
                if (dump == 8'd255)
                    charging <= 1'b1;
            end else if (seen[1]) begin
                charging <= 1'b0;
                ticks    <= ticks + 7'd1;
                if (ticks == 7'd127)
                    led <= ~led;
            end
        end
    end

endmodule
