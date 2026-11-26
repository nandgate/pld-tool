module decode2 (
    input  wire A0, A1, A2, A3, A4,
    output wire O0, O1, O2, O3
);
    assign O0 = A0 & A1 & A2;
    assign O1 = A0 & ~A1;
    assign O2 = ~A2 & A3 & ~A4;
    assign O3 = A0 & A1 & A2 & A3 & A4;
endmodule
