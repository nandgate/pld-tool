// toolcov — tool-coverage design (NOT a device test).
//
// Its outputs are chosen to exercise the output-resolution branches in
// assemble.py that the functional designs (decode*/busdec/hwtest) never hit:
//
//   zero  = 1'b0   -> constant-0 output   (zero product terms)
//   one   = 1'b1   -> constant-1 output   (one empty / always-true term)
//   buf_a = a      -> direct pass-through  (the "driver cell is None" branch)
//   inv_a = ~a     -> inverted pass-through (output-inverter / active-low path)
//   sop   = a & b  -> ordinary 2-level SOP, for contrast
//
// Correctness is proven functionally by verify.py (jed vs RTL). The reject
// paths, checksum round-trip, --sig round-trip, and max-PT depth are driven by
// test/toolcov_check.py (which also uses test/parity5.v).
module toolcov (
    input  wire a, b,
    output wire zero,
    output wire one,
    output wire buf_a,
    output wire inv_a,
    output wire sop
);
    assign zero  = 1'b0;
    assign one   = 1'b1;
    assign buf_a = a;
    assign inv_a = ~a;
    assign sop   = a & b;
endmodule
