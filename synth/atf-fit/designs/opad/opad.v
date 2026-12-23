// opad - a tri-state pad whose data is a constant.
//   y: low or released (open drain)
//   z: high or released
//   w: an ordinary tri-state output beside them
module opad(input en, input d, output y, output z, output w);
  assign y = en ? 1'bz : 1'b0;
  assign z = en ? 1'bz : 1'b1;
  assign w = en ? d : 1'bz;
endmodule
