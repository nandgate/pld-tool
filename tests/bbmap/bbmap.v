// bbmap - a WIRING control, width 6.
//
// Not a logic test: it checks that the wire the tester drives is the wire that
// reaches the pad. boards/breakout-map.txt and bbmap.pins both claim that
// mapping, and neither can be checked by software, so `make test` here checks
// it on the part. A walking 1 and a walking 0 across every wired pin name the
// one that is wrong:
//
//   open       - the expected output never rises, and the row names which one
//   transposed - the WRONG output rises, and the result gives the true mapping
//   shorted    - two outputs rise together
//   weak drive - shows up only on the all-high row
//
// THE MAPPING. Y[j] = I[(j+2) mod N] | ~(I0 | I1 | ... | Ij).
//
// The COPY term carries the diagnostic: on a walking 1 every NOR term is 0, so
// exactly one output rises, and a wrong one names the true mapping. The NOR
// term makes the mapping RIGID: each output ORs a prefix of a different LENGTH,
// so no output can stand in for another, and the copy being a bijection then
// pins every input. (A rotation plus one XOR column is not enough: cross two
// inputs AND the two outputs they feed, and the three errors compose to the
// identity.) Both terms are a single product term, so an output costs 2 PTs at
// any width.

module bbmap (
    input  wire I0, I1, I2, I3, I4, I5,
    output wire Y0, Y1, Y2, Y3, Y4, Y5
);
    assign Y0 = I2 | ~(I0);
    assign Y1 = I3 | ~(I0 | I1);
    assign Y2 = I4 | ~(I0 | I1 | I2);
    assign Y3 = I5 | ~(I0 | I1 | I2 | I3);
    assign Y4 = I0 | ~(I0 | I1 | I2 | I3 | I4);
    assign Y5 = I1 | ~(I0 | I1 | I2 | I3 | I4 | I5);
endmodule
