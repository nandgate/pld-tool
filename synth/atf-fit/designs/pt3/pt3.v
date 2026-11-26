// pt3 - a THREE-product-term cone: the smallest design that needs PT3 released
// into the sum (pt3_mux=sum). Disjoint terms so synthesis cannot restructure it.
module pt3(input a, input b, input c, input d, input e, input f, output y);
    assign y = (a & b) | (c & d) | (e & f);
endmodule
