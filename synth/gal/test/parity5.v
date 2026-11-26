// parity5 — 5-input parity = 16 product terms (a full SOP cover).
// Used by toolcov_check.py two ways:
//   - positive: placed on pin 18 (OLMC 4, 16-PT budget) it fits exactly 16/16,
//     exercising the deepest OR plane the assembler can fill.
//   - negative: placed on pin 14 (OLMC 0, 8-PT budget) it overflows, driving
//     assemble.py's product-term-budget reject path.
module parity5 (
    input  wire [4:0] a,
    output wire y
);
    assign y = ^a;
endmodule
