// keeper — the `set keeper on` device option (I/O bus keeper).
//
// A bus keeper is a weak latch on each pad: when nothing drives the pin, it is
// held at the level it was last driven to. On the ATF1504AS it is one chip-wide
// fuse (`config/termination`). This design gives the test one tri-state output,
// so it can put the pad into high-Z on demand and see what it holds:
//
//     y = en ? d : 1'bz
//
// keeper_tb.v says how the socket sees a held pad, and why only a pass is
// conclusive.

module keeper (
    input  wire d,
    input  wire en,
    output wire y
);
    assign y = en ? d : 1'bz;
endmodule
