// ptclk - a register clocked by a PRODUCT-TERM clock: `gate` is an ordinary
// input pin (not one of the global-clock pins 35/37/40), so the flop must clock
// off PT4 (pt4_func=clk, pt4_mux=clk_ce) instead of a global clock net.
// (`tests/spichip`'s strap latches clock off RSTn/pin 39, which is likewise not
// a global-clock pin.)

module ptclk(input gate, input d, output q);
    reg qr;
    always @(posedge gate) qr <= d;
    assign q = qr;
endmodule
