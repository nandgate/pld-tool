// Techmap: Yosys internal cells -> prjbureau cells.v primitives.
//
// Used for gate-level simulation (a project's `make gls`), after `dfflegalize` (which
// reduces complex DFFs to $_DFF_P_ / $_DFF_PP0_ / $_DFF_PP1_) and
// `abc -g <gate-list>` (which restricts ABC to a known set of gates).
//
// Escaped Verilog identifiers like `\$_NOT_` must have a *space* before the
// '(' that opens the port list -- whitespace terminates the escaped id.

module \$_NOT_ (input A, output Y);
  INV _TECHMAP_REPLACE_ (.A(A), .QN(Y));
endmodule

module \$_AND_ (input A, B, output Y);
  AND2 _TECHMAP_REPLACE_ (.A(A), .B(B), .Q(Y));
endmodule

module \$_OR_ (input A, B, output Y);
  OR2 _TECHMAP_REPLACE_ (.A(A), .B(B), .Q(Y));
endmodule

module \$_XOR_ (input A, B, output Y);
  XOR2 _TECHMAP_REPLACE_ (.A(A), .B(B), .Q(Y));
endmodule

module \$_XNOR_ (input A, B, output Y);
  XNOR2 _TECHMAP_REPLACE_ (.A(A), .B(B), .Q(Y));
endmodule

module \$_NAND_ (input A, B, output Y);
  NAND2 _TECHMAP_REPLACE_ (.A(A), .B(B), .QN(Y));
endmodule

module \$_NOR_ (input A, B, output Y);
  NOR2 _TECHMAP_REPLACE_ (.A(A), .B(B), .QN(Y));
endmodule

module \$_ANDNOT_ (input A, B, output Y);
  AND2I1 _TECHMAP_REPLACE_ (.A(A), .BN(B), .Q(Y));
endmodule

module \$_ORNOT_ (input A, B, output Y);
  OR2I1 _TECHMAP_REPLACE_ (.A(A), .BN(B), .Q(Y));
endmodule

module \$_MUX_ (input A, B, S, output Y);
  MUX2 _TECHMAP_REPLACE_ (.M0(A), .M1(B), .S0(S), .Q(Y));
endmodule

module \$_DFF_P_ (input C, D, output Q);
  DFF _TECHMAP_REPLACE_ (.CLK(C), .D(D), .Q(Q));
endmodule

// Async-reset DFF (positive clock, positive async reset, init=0).
// Produced by dfflegalize from $_DFF_PN0_ via reset-polarity normalization.
module \$_DFF_PP0_ (input C, R, D, output Q);
  DFFAR _TECHMAP_REPLACE_ (.CLK(C), .AR(R), .D(D), .Q(Q));
endmodule

// Async-set DFF (positive clock, positive async set, init=1).
module \$_DFF_PP1_ (input C, R, D, output Q);
  DFFAS _TECHMAP_REPLACE_ (.CLK(C), .AS(R), .D(D), .Q(Q));
endmodule

// Transparent D latch: prjbureau's cells.v declares LATCH with these ports, and
// the macrocell's `storage` fuse has a `latch` value. The caller needs
// `dfflegalize -cell $_DLATCH_P_ x`: without that cell in the list, Yosys
// refuses the design ("D latches are not supported") before the fitter sees it.
module \$_DLATCH_P_ (input E, D, output Q);
  LATCH _TECHMAP_REPLACE_ (.EN(E), .D(D), .Q(Q));
endmodule

// Tri-state output buffer. Used for bidirectional bus pins.
module \$_TBUF_ (input A, E, output Y);
  BUFTH _TECHMAP_REPLACE_ (.A(A), .ENA(E), .Q(Y));
endmodule
