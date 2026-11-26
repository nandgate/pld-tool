// drivetest - can the socket READ a driven HIGH reliably?
//
// Not a logic test: an electrical control for `fbcross`. Six outputs, one
// product term each, driven straight from two input pins, on the SAME six pins
// fbcross uses:
//
//   A=0 B=1  ->  010101   <-- fbcross's output pattern
//   A=1 B=0  ->  101010       the complement
//   A=1 B=1  ->  111111       all six high: the hardest drive case
//   A=0 B=0  ->  000000       all low: the control
//
// If 010101 drops bits here, the fault is in the board, the socket or the part,
// and has nothing to do with the fitter.

module drivetest (
    input  wire A,
    input  wire B,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3,
    output wire Y4,
    output wire Y5
);
    assign Y0 = A;
    assign Y1 = B;
    assign Y2 = A;
    assign Y3 = B;
    assign Y4 = A;
    assign Y5 = B;
endmodule
