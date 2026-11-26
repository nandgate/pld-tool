// invert - a bare inverter, the smallest design the fitter places.
// `y` follows `~a` combinationally; no clock, no register, no OE product term
// beyond a constant-enabled output.

module invert (
    input  wire a,
    output wire y
);
    assign y = ~a;
endmodule
