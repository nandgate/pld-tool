// setclr - the ASYNCHRONOUS SET, on a product term.
//
// A register asynchronously SET to 1 by a macrocell product term
// (`pt5_func=as`, `pt5_mux=as_oe`). The ATF15xx fabric has no global preset net
// - only GCLR - so where an async reset-to-0 rides a dedicated global wire, an
// async set-to-1 must be built out of a per-macrocell product term on PT5.
//
// A pinned async-set register keeps its pad: once `pt5_func=as`,
// `oe_mux=VCC_pt5` reads as plain VCC, so the output stays permanently enabled
// and PT5 is free to carry the set term. Both of the packer's choices are here:
//
//   P0, P1   PINNED async-set registers - the macrocell keeps its pad and PT5
//            carries the set term.
//
//   S        BURIED async-set register: read through the array by two
//            combinational outputs Y and Z, so the packer has to bury it and
//            drive the pads from readers.
//
//   C0       CONTROL - an ordinary register async-RESET to 0 through the
//            GLOBAL CLEAR net. No PT5 involvement at all.
//
// THE DISCRIMINATOR IS THAT ONE PIN DRIVES BOTH, TO OPPOSITE ENDS. RSTn is the
// dedicated CLR pad (pin 39), and it is simultaneously:
//
//     - the global clear net, which drives C0 to 0, and
//     - the literal on PT5, which sets P0/P1/S to 1.
//
// So a single assertion of RSTn must be observed driving some columns to 1 and
// others to 0 IN THE SAME INSTANT. If the PT5 async set is not engaging there
// is nowhere to hide: the set columns either follow the global clear to 0
// (wrong direction) or do not move at all (no async path). Neither can be
// mistaken for correct behaviour, and neither can be produced by a mis-mapped
// pin, because C0 is moving the other way on the same edge.
//
// And the set must happen WITH NO CLOCK EDGE - that is what "asynchronous"
// means and it is the property a synchronous-load implementation would fake.
// The testbench therefore has dedicated async steps that assert RSTn and sample
// while it is low, without pulsing CLK at all.
//
//   CLK  = TQFP 40  GCLK2, host-stepped
//   RSTn = TQFP 39  the CLR pad: global clear AND the PT5 literal

module setclr (
    input  wire CLK,
    input  wire RSTn,
    input  wire A,
    input  wire B,
    input  wire C,
    output wire P0,
    output wire P1,
    output wire Y,
    output wire Z,
    output wire C0
);

    reg p0, p1;
    reg s;
    reg c0;

    // ---- PINNED async SET to 1 (SPIchip's O[0..3] shape) ------------------
    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) p0 <= 1'b1;
        else       p0 <= A;
    end

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) p1 <= 1'b1;
        else       p1 <= A ^ B;
    end

    // ---- BURIED async SET to 1 (designs/aset's shape) ---------------------
    // Read through the array by TWO combinational outputs, which is what
    // forces the packer to bury it rather than give it a pad of its own.
    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) s <= 1'b1;
        else       s <= B & ~C;
    end

    // ---- CONTROL: async RESET to 0 via the GLOBAL CLEAR net ---------------
    // Same pin, opposite direction, no PT5. This is the column that makes the
    // async-set observation unambiguous.
    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) c0 <= 1'b0;
        else       c0 <= (A & ~B) | C;
    end

    assign P0 = p0;
    assign P1 = p1;
    assign Y  = s & A;
    assign Z  = s | B;
    assign C0 = c0;

endmodule
