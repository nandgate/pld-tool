// parity4 — 4-input parity = 8 product terms. Fills a GAL16V8 OLMC exactly
// (simple mode = 8 PT/output), the deepest OR plane that part can hold.
module parity4 (
    input  wire [3:0] a,
    output wire y
);
    assign y = ^a;
endmodule
