// fbobs - fbcross with the shared cone S BROUGHT OUT TO A PIN (YS).
//
// S is observed directly, alongside the same six readers, which separates "S
// itself is wrong" from "S is right and the readers' view of it is not".
// Pinning S changes the fit -- its macrocell now drives a pad as well as
// feeding the array -- so a result here is about this build, not proof about
// fbcross's.
//
// Everything else - the cone, the guards, the readers' pins - is fbcross's; see
// fbcross.v for the sizing and the self-diagnosis argument.

module fbobs (
    input  wire A,
    input  wire B,
    input  wire C,
    input  wire D,
    input  wire E,
    input  wire F,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3,
    output wire Y4,
    output wire Y5,
    output wire YS      // S itself, brought out to a pin for observation
);

    // 7-term shared cone. Do not "simplify" this - the term count is the
    // point, and anything <= 5 terms lets the packer skip sharing entirely.
    wire S = (A & B & C)          |
             (B & ~C & ~D)        |
             (A & C & ~D)         |
             (A & ~B & ~C & D)    |
             (~A & ~B & C & D)    |
             (~A & ~C & ~D)       |
             (~A & B & ~C);

    // Six readers of S, each with a distinct guard over E and F. The pins put
    // these in four different blocks - see fbobs.pins.
    assign Y0 = S & E;
    assign Y1 = S & ~E;
    assign Y2 = S & F;
    assign Y3 = S & ~F;
    assign Y4 = S & (E ^ F);
    assign Y5 = S & ~(E ^ F);
    assign YS = S;

endmodule
