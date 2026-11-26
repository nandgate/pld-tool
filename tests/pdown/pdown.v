// pdown — the `set pd1 on` device option (PD1 power-down pin).
//
// `set pd1 on` turns TQFP pin 5 into the PD1 power-down input and buries its
// macrocell (`config/pd1_pin_func`, one fuse). Asserting PD1 is documented to
// latch and freeze all device state and cut power.
//
// THE SHAPE. The simplest thing whose behaviour is visible every cycle:
//
//     y = a        a plain buffer
//
// so "does the part still respond to its inputs" is one read. With PD1 low the
// output tracks `a`; with PD1 high it should not. pdown_tb.v says what a frozen
// output is expected to read.
//
// NO PIN ROW FOR PIN 5. The option claims the pad, and `pack` refuses the
// combination if a signal is placed there (`test_options.py` section D).

module pdown (
    input  wire a,
    output wire y
);
    assign y = a;
endmodule
