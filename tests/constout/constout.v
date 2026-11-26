// constout - outputs tied to constants alongside real logic.
//
// The shape that fails: a spare strobe held low, an unused pin tied off, or a
// bus bit that folds to a constant. `z` has no driver in the netlist at all --
// yosys connects the port straight to the constant -- and `w` is the 1 case,
// which the macrocell reaches with an empty cover plus the XOR invert.

module constout(input a, input b, output y, output z, output w);
    assign y = a & b;
    assign z = 1'b0;
    assign w = 1'b1;
endmodule
