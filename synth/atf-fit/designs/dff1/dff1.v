module dff1(input clk, input d, output q);
  reg qr;
  always @(posedge clk) qr <= d;
  assign q = qr;
endmodule
