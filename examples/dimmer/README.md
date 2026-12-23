# dimmer

An LED whose brightness is set by a knob. The LED is only ever fully on or
fully off. It switches 62 500 times a second, too fast to see, and the knob
sets how much of each cycle it is on: pulse-width modulation (PWM).

It is `variable_blinky`'s board, unchanged.

## Parts

- the ATF1504AS breakout, with its oscillator jumper fitted (the clock is
  DIP 38), and the Arduino Nano that programs it (`svf_player/`)
- an LED
- a 100 kΩ potentiometer
- a 0.1 µF capacitor
- a push button
- resistors: two 1 kΩ, one 10 kΩ

## Wiring

Pins are the breakout's DIP numbers. 5 V and GND are the breakout's supply.

| DIP | signal | wire it to |
|---|---|---|
| 3 | `rst_n` | 10 kΩ to 5 V, and the push button to GND |
| 5 | `knob` | the 0.1 µF capacitor to GND, and 1 kΩ in series with the pot to 5 V |
| 6 | `led` | 1 kΩ, then the LED's anode; the LED's cathode to GND |

- **The pot** is used as a variable resistor: its wiper and one end.
- **The 1 kΩ in series with it** stops the pin shorting 5 V to GND when the pot
  is turned to zero.
- **Reset** needs its 10 kΩ: the CPLD has no pull-up resistors.

## Build and run

`make`, then `make program` with the Nano on the breakout's JTAG pins. Turn the
knob from off to full brightness.

The eye is far more sensitive to changes in dim light than in bright, so most
of the change you see comes in the first part of the knob's turn.

## How it works

The part measures the knob over and over, as `bargraph` does:

- **Discharge:** the pin drives low for 256 clocks, emptying the capacitor.
- **Charge:** the pin lets go, and the pot charges the capacitor until the pin
  reads high. Every 175 clocks of charging (about 44 µs) is one more level, up
  to 63.

The level sets the LED, in cycles of 64 clocks (16 µs):

- **On** for the first `level` clocks of each cycle, **off** for the rest.
- **Level 0:** always off. **Level 63:** on for 63 clocks of every 64.

At the start of each cycle a counter is loaded with the level, and counts down
while the LED is on. That needs no comparison between two 6-bit numbers, which
would cost far more logic.

**Adjusting the range.** If the LED reaches full brightness too early in the
knob's turn, or never does, change `STEP` in `dimmer.v`. The charge time
depends on the voltage at which the pin reads high, and on the tolerances of
the pot and the capacitor.

`dimmer.v` has the logic. `make sim` runs `dimmer_tb.v`, which models the
capacitor and, at eight knob settings, checks how many clocks the LED is on and
that it turns on once every 64 clocks.

**Other notes** are in `variable_blinky`: why the knob pin is open drain, why
`set keeper off`, and why the input needs no Schmitt trigger.
