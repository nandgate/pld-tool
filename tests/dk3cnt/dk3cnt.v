// dk3cnt - registers and a global clock on an ATF1502AS, on the ATF15XX-DK3
// board: a 23-bit free-running counter, its top four bits on the LEDs.
//
//   CLK  = TQFP 37 -> GCLK1     the board's 2 MHz crystal oscillator
//   LED1 = TQFP 28   cnt[19]    toggles at  2e6 / 2^20 = 1.907 Hz
//   LED2 = TQFP 25   cnt[20]
//   LED3 = TQFP 22   cnt[21]
//   LED4 = TQFP 19   cnt[22]    toggles at  0.238 Hz
//
// THE OSCILLATOR IS 2 MHz on this board, not the breakout's 4 MHz, and it
// reaches ONE of GCLK1/GCLK2 depending on jumper JP-GCLK. This design takes
// GCLK1 (pin 37), so JP-GCLK must be in the GCLK1 position - toward the SIDE
// of the board. In the GCLK2 position nothing clocks and every LED sits still.
// That is the first thing to check if the board looks dead.
//
// WHAT THE EYE ACTUALLY CHECKS. LED1..LED4 are four ADJACENT bits of one
// counter, so together they read as a 4-bit binary count advancing at 1.907 Hz,
// wrapping every 8.4 seconds. That is a much stronger thing to look at than a
// single blinking LED:
//
//   - a blinker proves only that SOMETHING toggles; a binary count proves the
//     carry chain, because 0111 -> 1000 flips all four LEDs in one step and no
//     wrong design produces that pattern by accident;
//   - the four rates are in strict 2:1 ratio, so a swapped output pair is
//     visible as the wrong LED being the fast one;
//   - a register that lost its clock freezes its LED while the others keep
//     moving, rather than failing silently.
//
// NO RESET (dk3clr adds one): the counter free-runs from whatever state
// programming leaves it in, which is observable either way.
//
// 23 bits is the smallest counter that brings 2 MHz into eye range, and it uses
// 23 of the part's 32 macrocells as registers.

module dk3cnt #(
    parameter WIDTH = 23        // sim overrides this; the fit uses the default
) (
    input  wire CLK,
    output wire LED1,
    output wire LED2,
    output wire LED3,
    output wire LED4
);

    reg [WIDTH-1:0] cnt;

    always @(posedge CLK)
        cnt <= cnt + 1'b1;

    assign LED1 = cnt[WIDTH-4];
    assign LED2 = cnt[WIDTH-3];
    assign LED3 = cnt[WIDTH-2];
    assign LED4 = cnt[WIDTH-1];

endmodule
