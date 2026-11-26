// cplxin - a complex-mode (tri-state) 16V8/20V8 design that reads an OLMC pin as
// an INPUT and leaves the other OLMCs unused (toolcov). In complex mode an OLMC
// left at AC1=0 takes its output enable from the /OE pin and drives whenever that
// pin is low; AC1=1 uses its own OE row, all 0 for an unused cell.
module cplxin (
    input  wire a, en, p,
    output wire y
);
    assign y = en ? (a & p) : 1'bz;
endmodule
