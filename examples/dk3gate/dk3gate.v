// dk3gate - an ATF1502AS example for Microchip's ATF15XX-DK3 board: two push
// buttons drive four LEDs through four different gate functions.
//
// This runs in the ATF15XX-DK3's TQFP44 socket: check it by eye on four LEDs,
// driven by two push buttons. The board's pins and polarities are in its user
// guide.
//
//   SW1 = TQFP 15    push button, ACTIVE HIGH (pressed = 1, pull-down when not)
//   SW2 = TQFP 14    push button, ACTIVE HIGH
//   LED1 = TQFP 28   LED anode to the pin, ACTIVE HIGH (1 = lit)
//   LED2 = TQFP 25
//   LED3 = TQFP 22
//   LED4 = TQFP 19
//
// WHY NOT A PASS-THROUGH. Copying the buttons straight to the LEDs is the
// weakest possible test: every wrong answer that preserves order still looks
// right, and a fitter that dropped the logic entirely would pass. Here the four
// LEDs are four
// DIFFERENT functions of the same two buttons, so the four button states give
// four distinct LED patterns:
//
//     SW2 SW1 | LED4 LED3 LED2 LED1
//      0   0  |  0    0    0    0
//      0   1  |  1    0    0    1
//      1   0  |  1    0    1    0
//      1   1  |  1    1    1    1
//
// Every LED changes in at least one transition, no two LEDs hold the same
// value across all four rows, and AND vs OR is separated by the two
// single-button rows. An output permutation, a stuck pad, or a collapsed
// cover all change the table rather than passing by luck.

module dk3gate (
    input  wire SW1,
    input  wire SW2,
    output wire LED1,
    output wire LED2,
    output wire LED3,
    output wire LED4
);

    assign LED1 = SW1;
    assign LED2 = SW2;
    assign LED3 = SW1 & SW2;
    assign LED4 = SW1 | SW2;

endmodule
