// twoclk - two registered outputs on two DIFFERENT global clocks.
module twoclk(input clka, input clkb, input d, output qa, output qb);
    reg ra, rb;
    always @(posedge clka) ra <= d;
    always @(posedge clkb) rb <= d;
    assign qa = ra;
    assign qb = rb;
endmodule
