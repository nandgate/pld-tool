// ioalias - a declared `io` pin copied straight to another output.
//
// `y = p` is a DIRECT pad-to-pad copy: after `opt` the two ports share one net,
// and keyed by net name one pin would silently vanish. designs/io1 has
// `y = ~p` instead, so its nets differ.

module ioalias(input a, input oe, inout p, output y);
  assign p = oe ? a : 1'bz;
  assign y = p;
endmodule
