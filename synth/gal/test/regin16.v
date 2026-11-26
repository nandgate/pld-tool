// regin16 - a registered 16V8/20V8 design that reads an OLMC pin as an INPUT and
// leaves the other OLMCs unused (toolcov). In registered mode an OLMC's feedback
// column carries the pin only when the cell is combinational (AC1=1); unused
// cells left at AC1=0 are registered outputs that drive whenever /OE is low.
module regin16 (
    input  wire clk, a, p,
    output reg  q
);
    always @(posedge clk)
        q <= a & p;
endmodule
