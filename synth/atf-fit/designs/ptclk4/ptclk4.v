// ptclk4 - a product-term-clocked register whose D-cone needs FOUR product terms.
//
// `designs/ptclk` proves the PT clock at a ONE-term cover. This is the same
// feature at the other end of its capacity: PT4 is spent on the clock, so the
// cone's four terms have to fit PT1/PT2/PT3/PT5 — the sum's remaining rows —
// and must NOT be laid down on PT4, which would overwrite the clock.
module ptclk4(input gate,
              input a, input b, input c, input d,
              input e, input f, input g, input h,
              output q);
    reg qr;
    always @(posedge gate) qr <= (a & b) | (c & d) | (e & f) | (g & h);
    assign q = qr;
endmodule
