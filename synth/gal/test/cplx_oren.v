// toolcov: OR (multi-PT) tri-state enable — the GAL OE is a SINGLE product term,
// so assemble.py must reject this. (OE = a0 | a1 = two product terms.)
module cplx_oren (input wire a0, a1, d, output wire y);
    assign y = (a0 | a1) ? d : 1'bz;
endmodule
