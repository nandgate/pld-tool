module busdec (
    input  wire [3:0] a,
    output wire [3:0] y
);
    assign y[0] = a[0] & a[1];
    assign y[1] = a[2] | a[3];          // OR -> exercises polarity on a bus bit
    assign y[2] = ~a[0] & a[3];
    assign y[3] = a[0] & a[1] & a[2] & a[3];
endmodule
