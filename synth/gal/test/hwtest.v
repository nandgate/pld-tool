// hwtest — ATF22V10C combinational bring-up test.
//
// 4 inputs, 4 outputs, all 16 input combinations. Each output is a DIFFERENT function
// with a distinct signature across the sweep, so a stuck / swapped / bridged
// output pin is unambiguous:
//
//   y0 = AND(a)     high only at a = 1111   (catches stuck-high)
//   y1 = OR(a)      low  only at a = 0000   (catches stuck-low)
//   y2 = XOR(a)     parity, toggles often   (exercises the OR plane, 8 PT)
//   y3 = minterm    high only at a = 1010   (complement literals; a unique row)
//
// Not an oracle design: validated functionally by verify.py (jed vs RTL), not
// by a GALasm bit-diff.
module hwtest (
    input  wire [3:0] a,
    output wire [3:0] y
);
    assign y[0] =  a[0] &  a[1] &  a[2] &  a[3];
    assign y[1] =  a[0] |  a[1] |  a[2] |  a[3];
    assign y[2] =  a[0] ^  a[1] ^  a[2] ^  a[3];
    assign y[3] = ~a[0] &  a[1] & ~a[2] &  a[3];
endmodule
