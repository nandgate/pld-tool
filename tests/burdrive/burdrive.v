// burdrive - `drivetest`'s six outputs, driven from `fbpos`'s cone.
//
// `drivetest` reads pads driven straight from pads; `fbpos` reads a buried
// macrocell through feedback. This design sits between them: the cone is
// `fbpos`'s (six product terms over four inputs), on drivetest's six output
// pins. The six readers take S and ~S alternately, so the two output patterns
// are:
//
//   S = 0  ->  010101
//   S = 1  ->  101010
//
// The packer does not give the cone a buried cell (`(* keep *)` on S does not
// change that): the cone fits a macrocell, so outputs compute it or read it
// back from another output. The fit report shows how each output is built.

module burdrive (
    input  wire A,
    input  wire B,
    input  wire C,
    input  wire D,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3,
    output wire Y4,
    output wire Y5
);

    wire S = (~A & ~B & ~C &  D) |
             ( A &  B & ~C &  D) |
             (~A &  B & ~D)      |
             ( B &  C & ~D)      |
             ( A & ~B & ~C & ~D) |
             ( A & ~B &  C &  D);

    assign Y0 =  S;
    assign Y1 = ~S;
    assign Y2 =  S;
    assign Y3 = ~S;
    assign Y4 =  S;
    assign Y5 = ~S;

endmodule
