// dk3clr - the GLOBAL CLEAR on an ATF1502AS, on the ATF15XX-DK3 board.
//
// An asynchronous reset that routes onto the device-global GCLR net and clears
// the registers. `dk3cnt` is exactly this design with no reset, so a difference
// in behaviour can only be the clear.
//
//   CLK  = TQFP 37 -> GCLK1     the board's 2 MHz crystal oscillator
//   RSTn = TQFP 39 -> GCLR      SW-GCLR, ACTIVE LOW (pressed = 0)
//   LED1 = TQFP 28   cnt[19]    1.907 Hz
//   LED2 = TQFP 25   cnt[20]
//   LED3 = TQFP 22   cnt[21]
//   LED4 = TQFP 19   cnt[22]
//
// JUMPER JPGCLR MUST BE FITTED. Without it pin 39 is a No Connect, and a
// FLOATING ASYNC CLEAR HOLDS THE DESIGN IN RESET: the counter sits dark and
// looks like a dead fit. JP-GCLK stays in the GCLK1 position and JPL1..JPL4
// stay fitted, as for dk3cnt.
//
// WHAT THE EYE CHECKS, and why ASYNCHRONOUS is the observable:
//
//   press  -> all four LEDs go dark IMMEDIATELY, at the moment of the press,
//             not at the next count boundary. The LED field advances at
//             1.907 Hz, so a SYNCHRONOUS reset would show a visible lag of up
//             to half a second on a random press, and an unclocked one would
//             not go dark at all.
//   hold   -> they stay dark. The counter is held, not merely passing 0000.
//   release-> the count restarts from 0000, so LED4 stays dark for the first
//             four seconds of every run. Seeing that after a release is what
//             separates "cleared" from "dead": a dead design is also dark.
//
// The reset is ACTIVE LOW because the board's SW-GCLR pulls pin 39 to GND
// through the button and holds it at VccIO through a pull-up otherwise. The
// fitter puts that polarity on the GCLR net's own invert fuse; nothing in this
// RTL inverts anything.

module dk3clr #(
    parameter WIDTH = 23        // sim overrides this; the fit uses the default
) (
    input  wire CLK,
    input  wire RSTn,
    output wire LED1,
    output wire LED2,
    output wire LED3,
    output wire LED4
);

    reg [WIDTH-1:0] cnt;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) cnt <= {WIDTH{1'b0}};
        else       cnt <= cnt + 1'b1;
    end

    assign LED1 = cnt[WIDTH-4];
    assign LED2 = cnt[WIDTH-3];
    assign LED3 = cnt[WIDTH-2];
    assign LED4 = cnt[WIDTH-1];

endmodule
