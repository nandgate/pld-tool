// fbex22 — GAL22V10 bidirectional-feedback probe (the 22V10 sibling of fbex).
//
// `bus` is a true tri-state I/O: the device drives it with `din` when `oen` is
// high, and releases it otherwise. `y` reads the PAD back into the array, so in
// the released vectors the value y sees is whatever the outside world put there.
//
// That is what makes an `io` pin testable rather than ambiguous. The direction is
// not free state to guess at -- the OE term (`oen`) fixes it for every vector --
// so a generated test drives the pad where the device has let go and senses it
// where the device drives, and `y` proves the pad really did feed back.
module fbex22 (
    input  wire din,
    input  wire oen,
    input  wire gate,
    inout  wire bus,
    output wire y
);
    assign bus = oen ? din : 1'bz;
    assign y   = bus & gate;
endmodule
