// button_counter - counts presses of a button, in binary on eight LEDs, with
// debouncing switched on or off by a pin.
//
// A push button's contacts bounce: for a few milliseconds after a press or a
// release, they open and close many times. Counted as it comes, one press
// adds several.
//   debounce = 0: every press the pin shows is counted, bounces included
//   debounce = 1: a new level counts only once the button has held it for
//                 2^16 clocks (16.4 ms); the bounces never last that long
module button_counter (
    input  wire       clk,       // 4 MHz
    input  wire       rst_n,     // reset, active low
    input  wire       button,    // low while pressed
    input  wire       debounce,  // 1 = debouncing on
    output reg  [7:0] count      // high = LED on
);

    reg  [1:0] down;     // the button, synchronised to clk: 1 = pressed
    reg        clean;    // the button, debounced: 1 = pressed
    reg [15:0] held;     // clocks the button has differed from `clean`
    reg        was;      // the counted level, one clock ago

    wire now = debounce ? clean : down[1];   // the level being counted

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            down  <= 2'b00;
            clean <= 1'b0;
            held  <= 16'd0;
            was   <= 1'b0;
            count <= 8'd0;
        end else begin
            down <= {down[0], ~button};

            if (down[1] == clean)
                held <= 16'd0;               // no change, or a bounce back
            else if (held == 16'hFFFF) begin
                clean <= down[1];            // held long enough: take it
                held  <= 16'd0;
            end else
                held <= held + 16'd1;

            was <= now;
            if (now && !was)
                count <= count + 8'd1;       // a press
        end
    end

endmodule
