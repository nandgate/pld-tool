// dk3io - TRI-STATE and pad READBACK on an ATF1502AS, on the ATF15XX-DK3 board.
//
// A true bidirectional pin: the macrocell drives the pad through an
// output-enable product term AND the pad feeds back into the array as an input.
//
// THE PROBLEM THIS BOARD POSES, and how it is solved without adding a wire.
// On the DK3 a released (hi-Z) pin and a pin driven to its inactive level look
// identical: an LED is dark either way, a segment is dark either way. So the
// board cannot, by inspection, tell tri-state from ordinary driving.
//
// The way out is that **TQFP 44 is SW8**, and the switch network gives that pin
// an external agent: a 1 kOhm pull-down holds it LOW, and pressing SW8 pulls it
// HIGH through 1 kOhm. A CMOS output beats either. So pin 44 can be driven by
// the CPLD, released to the outside world, and read back - all on the board as
// it stands.
//
//   CLK  = TQFP 37 -> GCLK1     the board's 2 MHz crystal oscillator
//   RSTn = TQFP 39 -> GCLR      SW-GCLR, active low
//   OEN  = TQFP 15   SW1        press to ENABLE the output driver
//   IOP  = TQFP 44   SW8        the bidirectional pin under test
//   LED1 = TQFP 28              what the pad READS BACK
//   LED2 = TQFP 25              the output enable, so the mode is visible
//   LED3 = TQFP 22              the value being driven - the reference
//
// Needs jumpers JPS1 and JPS8 (the two switches) and JPL1..JPL3. JP-GCLK in
// the GCLK1 position, JPGCLR fitted. JPDSP1 may stay fitted; this design does
// not drive the display.
//
// WHY THE DRIVEN VALUE BLINKS. If the pin were driven to a CONSTANT, the whole
// experiment would be imitable by a plain OR gate: "LED1 lights when SW1 or SW8
// is pressed" needs no tri-state at all, and passing that proves nothing. So
// the enabled driver carries a 1.907 Hz square wave, and LED3 shows that same
// wave unconditionally. Then:
//
//   SW1 held (OE on)   -> LED1 BLINKS, in step with LED3, whatever SW8 does.
//                         The pin is being driven, and the readback path sees
//                         what we drive.
//   SW1 released, SW8 released -> LED1 dark and STEADY while LED3 keeps
//                         blinking. The driver really is off and the pull-down
//                         owns the pin.
//   SW1 released, SW8 held     -> LED1 lit and STEADY. The pad is reading the
//                         outside world.
//
// No combinational function of SW1 and SW8 produces "blinks in step with LED3
// only while SW1 is held", so the observation cannot be passed by accident.
// A stuck-enabled OE shows as LED1 blinking when SW1 is released; a stuck-off
// OE shows as LED1 ignoring SW1 and following SW8 only.

module dk3io #(
    parameter WIDTH = 20        // cnt[19] = 2 MHz / 2^20 = 1.907 Hz
) (
    input  wire CLK,
    input  wire RSTn,
    input  wire OEN,
    inout  wire IOP,
    output wire LED1,
    output wire LED2,
    output wire LED3
);

    reg [WIDTH-1:0] cnt;

    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) cnt <= {WIDTH{1'b0}};
        else       cnt <= cnt + 1'b1;
    end

    wire blink = cnt[WIDTH-1];

    assign IOP  = OEN ? blink : 1'bz;
    assign LED1 = IOP;                  // the pad read back through the array
    assign LED2 = OEN;
    assign LED3 = blink;

endmodule
