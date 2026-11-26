// iobus - a bidirectional bus.
//
// SPIchip's D-bus shape, reduced to the smallest thing that still has all of
// its parts. `tristate` covers a macrocell turning its pad OFF; this covers the
// other half: the pad also feeds BACK into the array, so the same physical pin
// is both a driver and an input (`io` in `.pins`, `inout` in Verilog).
//
// Placement lives in iobus.pins and nowhere else. The clock is on GCLK3, not
// GCLK2 - see the note in iobus.pins.
//
// Bus protocol, exactly as the host drives it:
//   RD = 0  the HOST owns the bus. The CPLD's drivers are off and each pad
//           feeds the array; a rising CLK captures the four pads into q.
//   RD = 1  the CPLD owns the bus and drives a function of q back out.
// The capture is gated on !RD so the part can never latch its own output, and
// host and part never drive at the same time.
//
// The driven-back function is deliberately a rotate with one inversion:
//
//   D0 <= q3    D1 <= q0    D2 <= q1    D3 <= ~q2
//
// Every output takes its value from a DIFFERENT captured bit, so a swapped or
// mis-mapped bus wire changes the observed table rather than cancelling out -
// a straight read-back (D <= q) would look identical under any permutation
// that is applied to both the capture and the drive. The inversion on D3
// breaks the remaining rotational symmetry.

module iobus (
    input  wire CLK,
    input  wire RSTn,
    input  wire RD,
    inout  wire D0,
    inout  wire D1,
    inout  wire D2,
    inout  wire D3
);

    reg q0, q1, q2, q3;

    // Capture from the PADS - this is the feedback path under test. Gated on
    // !RD so the part never samples its own drivers.
    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) begin
            q0 <= 1'b0;
            q1 <= 1'b0;
            q2 <= 1'b0;
            q3 <= 1'b0;
        end else if (!RD) begin
            q0 <= D0;
            q1 <= D1;
            q2 <= D2;
            q3 <= D3;
        end
    end

    // Drive back. OE is a single hoisted term per pad - NOT nested inside the
    // data expression, which is the shape that folded an address bit into
    // SPIchip's output-enable and stopped the bus driving during reads.
    assign D0 = RD ?  q3 : 1'bz;
    assign D1 = RD ?  q0 : 1'bz;
    assign D2 = RD ?  q1 : 1'bz;
    assign D3 = RD ? ~q2 : 1'bz;

endmodule
