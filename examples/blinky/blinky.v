// blinky - an LED that blinks about once a second.
//
// A 22-bit counter runs from the 4 MHz clock. Its top bit changes state every
// 2^21 clocks (0.52 s), and that bit is the LED.
module blinky (
    input  wire clk,     // 4 MHz
    input  wire rst_n,   // reset, active low
    output wire led      // high = LED on
);

    reg [21:0] count;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            count <= 22'd0;
        else
            count <= count + 22'd1;
    end

    assign led = count[21];

endmodule
