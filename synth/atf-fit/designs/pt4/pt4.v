// pt4 - a FOUR-product-term cone: needs PT3 and PT4 both released into the sum.
module pt4(input a, input b, input c, input d, input e, input f, input g, input h, output y);
    assign y = (a & b) | (c & d) | (e & f) | (g & h);
endmodule
