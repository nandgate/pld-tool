module tri2(input d, input e1, input e2, output y);
  assign y = (e1 & e2) ? d : 1'bz;
endmodule
