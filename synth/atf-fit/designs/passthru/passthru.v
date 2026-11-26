// passthru - regression design for the bare input-to-output pass-through.
//
// `assign y0 = a;` makes yosys MERGE the two port nets, so in the word-level
// netlist the output port and the input port are the same bit and no cell
// drives it - the input PAD does. Read naively that is a dangling net:
//
//     WordError: output y0[0] is undriven
//
// Two pass-throughs, not one: each output must be given its OWN fresh net. A
// fix that allocated a single buffer net and reused it would tie y0 and y1
// together and still pass a one-output test.
//
// y2 is ordinary logic sharing the same inputs, so the mix of merged and
// cell-driven outputs is covered in one design.
//
// Buffering the merged net onto ITSELF is the trap here: that emits `Y = Y`, a
// self-loop.

module passthru (
    input  wire a,
    input  wire b,
    output wire y0,
    output wire y1,
    output wire y2
);

    assign y0 = a;        // pure pass-through
    assign y1 = b;        // second one - must not share y0's buffer net
    assign y2 = a & b;    // ordinary cell-driven output alongside

endmodule
