module decode1 (
    input  wire A0, A1, A2, A3,
    output wire O0, O1, O2
);
    assign O0 = A0 & A1 & A2;
    assign O1 = A0 | A1;
    assign O2 = A2 & A3;
endmodule
