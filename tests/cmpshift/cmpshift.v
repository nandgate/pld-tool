// cmpshift - comparisons and shifts through the open flow.
//
// What each output is here to prove, and none of them is redundant:
//
//   LT  / LE   variable-vs-variable unsigned compare, and its complement form
//   SGT        SIGNED compare -- the sign-bit bias, which is the half most
//              likely to be wrong and invisible on small positive numbers
//   LTK / GEK  compare against a CONSTANT, the case real RTL actually writes
//              and the one that should collapse to a couple of product terms
//   SH0..SH2   a VARIABLE right shift: a barrel, not wiring

module cmpshift(
    input  A0, input A1, input A2, input A3,
    input  B0, input B1, input B2, input B3,
    output LT, output LE, output SGT, output LTK, output GEK,
    output SH0, output SH1, output SH2
);
    wire [3:0] a  = {A3, A2, A1, A0};
    wire [3:0] b  = {B3, B2, B1, B0};
    wire [3:0] sh = a >> b[1:0];

    assign LT  = a < b;
    assign LE  = a <= b;
    assign SGT = $signed(a) > $signed(b);
    assign LTK = a < 10;
    assign GEK = a >= 3;
    assign SH0 = sh[0];
    assign SH1 = sh[1];
    assign SH2 = sh[2];
endmodule
