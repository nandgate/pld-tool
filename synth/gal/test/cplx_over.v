// toolcov: complex-mode 7-PT budget. y is an 8-PT always-on parity; z is a
// tri-state output whose 1'bz forces the chip into complex mode, dropping every
// output to a 7-PT budget — so the 8-PT y no longer fits and must be rejected.
module cplx_over (input wire a0, a1, a2, a3, en, output wire y, output wire z);
    assign y = a0 ^ a1 ^ a2 ^ a3;
    assign z = en ? a0 : 1'bz;
endmodule
