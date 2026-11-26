module io1(input a, input oe, output y, inout p);
  assign p = oe ? a : 1'bz;
  assign y = ~p;
endmodule
