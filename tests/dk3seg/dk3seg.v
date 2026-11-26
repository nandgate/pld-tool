// dk3seg - ACTIVE-LOW outputs on an ATF1502AS, driving the ATF15XX-DK3's
// 7-segment display.
//
// The DK3's 7-segment displays are common ANODE - the anode sits at VccIO
// through a resistor and the CPLD pin is the CATHODE - so a segment lights when
// its pin is driven 0. On the fabric this is the macrocell's XOR-invert, which
// should cost nothing: the sum is complemented on the way to the pad rather than
// by a gate.
//
//   CLK   = TQFP 37 -> GCLK1    the board's 2 MHz crystal oscillator
//   RSTn  = TQFP 39 -> GCLR     SW-GCLR, active low
//   DSP1  = TQFP 27/33/30/21/18/23/20 = segments A B C D E F G, ACTIVE LOW
//   DSP1 DOT = TQFP 31, ACTIVE LOW
//
// Needs jumper JPDSP1 fitted (it connects DSP1's common anode to VccIO).
// JP-GCLK stays in GCLK1 and JPGCLR stays fitted. The four individual LEDs are
// NOT driven by this design - only the leftmost digit lights.
//
// WHAT THE EYE CHECKS. The display counts hex 0 1 2 ... 9 A b C d E F and
// wraps, one digit every 0.52 s, and the DOT blinks at a DIFFERENT rate
// (3.8 Hz, from a lower bit of the same counter) so it cannot be confused with
// the digit's own timing.
//
//   - A hex digit sequence is a far stronger observable than a lit segment:
//     all seven segments take both values across the 16 states, every state has
//     a distinct pattern, and adjacent states differ in several segments at
//     once. A stuck-low pin shows as a segment that never goes out; a stuck-high
//     one as a segment that never lights; a swapped pair shows as a garbled
//     glyph rather than a shifted count.
//   - If the ACTIVE-LOW sense were wrong end to end, the display would show the
//     photographic negative of each glyph - every segment lit except the ones
//     that should be. That is unmistakable, and it is the failure this design
//     exists to catch.
//
// The counter and its clear are dk3cnt's and dk3clr's unchanged.

module dk3seg #(
    parameter WIDTH = 23        // sim overrides this; the fit uses the default
) (
    input  wire CLK,
    input  wire RSTn,
    output wire SEGA,           // all eight are ACTIVE LOW
    output wire SEGB,
    output wire SEGC,
    output wire SEGD,
    output wire SEGE,
    output wire SEGF,
    output wire SEGG,
    output wire SEGDP
);

    reg [WIDTH-1:0] cnt;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) cnt <= {WIDTH{1'b0}};
        else       cnt <= cnt + 1'b1;
    end

    wire [3:0] digit = cnt[WIDTH-1 -: 4];

    // Active-HIGH segment pattern {A,B,C,D,E,F,G}; the pins invert it below, so
    // the glyph table reads the way a person would write it.
    reg [6:0] seg;
    always @* begin
        case (digit)
            4'h0: seg = 7'b1111110;
            4'h1: seg = 7'b0110000;
            4'h2: seg = 7'b1101101;
            4'h3: seg = 7'b1111001;
            4'h4: seg = 7'b0110011;
            4'h5: seg = 7'b1011011;
            4'h6: seg = 7'b1011111;
            4'h7: seg = 7'b1110000;
            4'h8: seg = 7'b1111111;
            4'h9: seg = 7'b1111011;
            4'ha: seg = 7'b1110111;
            4'hb: seg = 7'b0011111;
            4'hc: seg = 7'b1001110;
            4'hd: seg = 7'b0111101;
            4'he: seg = 7'b1001111;
            4'hf: seg = 7'b1000111;
        endcase
    end

    assign SEGA  = ~seg[6];
    assign SEGB  = ~seg[5];
    assign SEGC  = ~seg[4];
    assign SEGD  = ~seg[3];
    assign SEGE  = ~seg[2];
    assign SEGF  = ~seg[1];
    assign SEGG  = ~seg[0];
    assign SEGDP = ~cnt[WIDTH-5];        // 3.81 Hz - twice the digit rate

endmodule
