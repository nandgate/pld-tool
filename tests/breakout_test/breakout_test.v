// breakout_test - board bring-up test for the ATF1502/ATF1504 TQFP44 breakout.
//
// Walks a pulse across the package I/O pins ONE AT A TIME, in physical pin
// order (lowest pin number first). The pin being tested is actively driven
// with a pulse burst; every other test pin is TRISTATED (high-Z). Only ever
// one pin drives at a time, so:
//   - A solder bridge between two pins cannot cause output contention.
//   - A bridge is revealed: while a pin is the active (driven) pin, a bridged
//     neighbour - which should be floating - echoes its pulses.
//   - An open joint shows no pulse when that pin is the active one.
//
// Pin numbering is 1-based (physical package pins, as on every datasheet).
// The physical-pin order is set by breakout_test.pins: this module produces
// NUM_IO generic outputs O_0..O_(NUM_IO-1), and the `out` rows map each to a
// physical pin in ascending order, so the walk runs pin 2, 3, 5, ...
//
// Excluded from the walk: the JTAG pins (pin 1 = TDI, 7 = TMS, 26 = TCK,
// 32 = TDO), the VCC/GND pins, and the two pins used here as inputs (CLK, RSTn).
//
// Parameters:
//   NUM_IO    - number of test pins to walk. Defaults to PINSPEC_NUM_OUT, which
//               pinspec.py derives from the `out` rows of breakout_test.pins.
//               The testbench overrides it to a small value for a fast sim.
//   DWELL_W   - dwell per pin = 2^DWELL_W clocks. Bigger = slower walk.
//   PULSE_BIT - which dwell-counter bit drives the pulse. The active pin emits
//               2^(DWELL_W - PULSE_BIT) toggles per slot. Must be < DWELL_W.

`include "breakout_test.pinspec.vh"

module breakout_test #(
    parameter NUM_IO    = `PINSPEC_NUM_OUT,
    parameter DWELL_W   = 18,
    parameter PULSE_BIT = 13
) (
    input  wire               CLK,   // global clock (osc or bench generator)
    input  wire               RSTn,  // active-low reset: parks at the first pin
    output wire [NUM_IO-1:0]  O      // test pins (tristate); mapped by .pin file
);

    localparam IDX_W = (NUM_IO > 1) ? $clog2(NUM_IO) : 1;

    reg [DWELL_W-1:0] dwell;   // time spent on the current pin
    reg [IDX_W-1:0]   index;   // which test pin is currently being driven

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) begin
            dwell <= {DWELL_W{1'b0}};
            index <= {IDX_W{1'b0}};
        end else begin
            dwell <= dwell + 1'b1;
            if (&dwell) begin                       // dwell about to wrap
                if (index == NUM_IO - 1)
                    index <= {IDX_W{1'b0}};
                else
                    index <= index + 1'b1;
            end
        end
    end

    // The pulse the active pin emits during its slot.
    wire pulse = dwell[PULSE_BIT];

    // Drive only the selected pin; tristate all others.
    genvar n;
    generate
        for (n = 0; n < NUM_IO; n = n + 1) begin : iodrv
            assign O[n] = (index == n) ? pulse : 1'bz;
        end
    endgenerate

endmodule
