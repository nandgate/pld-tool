// Smoke-test design for the GAL SOP front end.
//
// A classic combinational address decoder -- exactly the kind of glue these
// parts are used for. 16-bit address in, several active-low chip selects out,
// plus one multi-region select to exercise multi-product-term outputs.
//
// Combinational only (no clock, no registers): the PLD flow's day-one scope.
module addr_decode (
    input  wire [15:0] a,
    input  wire        mreq_n,   // bus qualifier (active low)
    output wire        rom_cs_n, // 0x0000-0x3FFF
    output wire        ram_cs_n, // 0x4000-0xBFFF (two regions OR'd)
    output wire        io_cs_n,  // 0xE000-0xE0FF
    output wire        vid_cs_n  // 0xC000-0xCFFF
);
    wire sel = ~mreq_n;

    assign rom_cs_n = ~(sel & (a[15:14] == 2'b00));
    // RAM spans 0x4000-0x7FFF and 0x8000-0xBFFF -> two product terms.
    assign ram_cs_n = ~(sel & ((a[15:14] == 2'b01) | (a[15:14] == 2'b10)));
    assign io_cs_n  = ~(sel & (a[15:8]  == 8'hE0));
    assign vid_cs_n = ~(sel & (a[15:12] == 4'hC));
endmodule
