// olmcin16 - OLMC pins 12 and 13 used as INPUTS in 16V8 simple mode (toolcov).
// A board glue design often needs this: an input on pin 12 or 13 of a 16V8
// whose other OLMCs are outputs.
module olmcin16 (
    input  wire a, b,
    input  wire p12, p13,
    output wire y0, y1, y2
);
    assign y0 = p12 & a;
    assign y1 = p13 & ~b;
    assign y2 = p12 | p13;
endmodule
