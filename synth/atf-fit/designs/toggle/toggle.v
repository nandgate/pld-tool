module toggle(input clk, output q);
  reg qr = 0;
  always @(posedge clk) qr <= ~qr;
  assign q = qr;
endmodule
