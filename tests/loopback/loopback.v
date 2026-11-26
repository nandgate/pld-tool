// loopback - combinational test: four inputs, four outputs, no clock.
//
// Every output is a pure function of the four inputs, so the test sweeps all 16
// input combinations and compares the part with the iverilog truth table. The
// four functions are chosen so that ANY permutation of the inputs or of the
// outputs produces a different truth table, so a swapped pair of wires shows up
// as a mismatch rather than passing by luck:
//
//   Y0 depends on A alone          (identifies A, and the Y0 pin)
//   Y1 is symmetric in A,B         (but differs from every other column)
//   Y2 brings in C
//   Y3 is the NOR of all four      (unique: the only column that is 1 at
//                                   input 0000)

module loopback (
    input  wire A,
    input  wire B,
    input  wire C,
    input  wire D,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3
);

    assign Y0 = A;
    assign Y1 = A ^ B;
    assign Y2 = (A & B) | C;
    assign Y3 = ~(A | B | C | D);

endmodule
