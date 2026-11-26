// wide6 - a cone needing SIX product terms: one more than a macrocell's five,
// so it is split across two macrocells via the cascade chain. y is forced onto
// pin 44 (pad M11 / MC11), and the overflow lands on MC10 (the chain runs
// n-1 -> n).

module wide6(input a, b, c, d, e, f, g, h, i, j, k, l, output y);
    assign y = (a & b) | (c & d) | (e & f) | (g & h) | (i & j) | (k & l);
endmodule
