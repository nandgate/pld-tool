// asetpin - a PINNED async-set register (output IS the $_DFF_PP1_). The
// macrocell keeps its pad: PT5 carries the set term, and oe_mux=VCC_pt5 reads as
// plain VCC once pt5_func=as, so the output stays permanently enabled.
// (designs/asettri is the case that IS a conflict.)

module asetpin(input clk, input rstn, input a, output o);
    reg s;
    always @(posedge clk or negedge rstn)
        if (!rstn) s <= 1'b1;
        else       s <= a;
    assign o = s;
endmodule
