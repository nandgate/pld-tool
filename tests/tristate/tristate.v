// tristate - output enable / high-Z.
//
// Turning a pad OFF: each output is driven only while OE is high.
//
// NOTE on what this does and does not test. `.pins` has no role for the
// device's DEDICATED global output-enable net, so the OE1 pad is used here as an
// ordinary logic input. What gets exercised is the PER-PIN OE product term
// that the flow's tribuf pass + ATF techmap infer from `1'bz` - which is the
// mechanism real designs use. The global OE1 net is NOT under test.
//
// Every output is 0 at A=0,B=0, so that row also distinguishes high-Z from
// driven-low under a one-sided pull-up.

module tristate (
    input  wire OE,
    input  wire A,
    input  wire B,
    output wire Y0,
    output wire Y1,
    output wire Y2,
    output wire Y3
);

    // OE is hoisted out to a single term per pin - deliberately NOT nested
    // inside the data expression. That nesting is what produced the SPIchip
    // bug, where the OE product term silently picked up a data input.
    assign Y0 = OE ? A       : 1'bz;
    assign Y1 = OE ? B       : 1'bz;
    assign Y2 = OE ? (A & B) : 1'bz;
    assign Y3 = OE ? (A | B) : 1'bz;

endmodule
