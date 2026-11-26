// tri25 - a TRI-STATE output on pin 25 (pad M46 / MC46). inv25 proves MC46's
// reconstructed oe_mux can turn the driver always-on; this proves the product-
// term output-enable path (pt5_func=oe) works on the same reconstructed pad —
// which is how breakout_test actually drives pin 25.
module tri25(input d, input en, output y);
  assign y = en ? d : 1'bz;
endmodule
