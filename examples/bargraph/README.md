# bargraph

Eight LEDs showing where a knob is turned, as a bar or as a single dot, chosen
by a mode pin: the CPLD as an LM3914.

It is `scanner`'s board with one more wire, on DIP 14.

## Parts

- the ATF1504AS breakout, with its oscillator jumper fitted (the clock is
  DIP 38), and the Arduino Nano that programs it (`svf_player/`)
- eight LEDs
- a 100 kΩ potentiometer
- a 0.1 µF capacitor
- a push button
- resistors: nine 1 kΩ, one 10 kΩ

## Wiring

Pins are the breakout's DIP numbers. 5 V and GND are the breakout's supply.

| DIP | signal | wire it to |
|---|---|---|
| 3 | `rst_n` | 10 kΩ to 5 V, and the push button to GND |
| 5 | `knob` | the 0.1 µF capacitor to GND, and 1 kΩ in series with the pot to 5 V |
| 14 | `bar` | 5 V for a bar, GND for a dot |
| 6 to 13 | `led[0]` to `led[7]` | each: 1 kΩ, then an LED's anode; the LED's cathode to GND |

- **The pot** is used as a variable resistor: its wiper and one end.
- **The 1 kΩ in series with it** stops the pin shorting 5 V to GND when the pot
  is turned to zero.
- **DIP 14 must be wired** to one or the other: a pin left open floats in this
  design. A switch between 5 V and GND works too.
- **Reset** needs its 10 kΩ: the CPLD has no pull-up resistors.

## Build and run

`make`, then `make program` with the Nano on the breakout's JTAG pins. Turn the
knob: the bar grows from no LEDs to all eight. Move the DIP 14 wire to switch
between bar and dot.

## How it works

The part measures the knob over and over, a few hundred times a second:

- **Discharge:** the pin drives low for 256 clocks, emptying the capacitor.
- **Charge:** the pin lets go, and the pot charges the capacitor until the pin
  reads high. Every 1 400 clocks of charging (350 µs) is one more LED, up to
  eight.
- **Show:** when the charge ends, the count becomes the level the LEDs show,
  and it holds until the next measurement ends.

The charge time grows in proportion to the pot's resistance, so the level
follows the knob's position:

- **Bar** (DIP 14 high): every LED up to the level is lit.
- **Dot** (DIP 14 low): only the LED at the level is lit.
- At level 0 no LED is lit in either mode.

**Adjusting the range.** If the top LED lights too early in the knob's turn,
or never lights, change `STEP` in `bargraph.v`. The charge time depends on the
voltage at which the pin reads high, and on the tolerances of the pot and the
capacitor, so the right value varies a little from board to board.

`bargraph.v` has the logic. `make sim` runs `bargraph_tb.v`, which models the
capacitor and checks both modes at eight knob settings, including each side of
an LED boundary and past the top.

**Other notes** are in `variable_blinky`: why the knob pin is open drain, why
`set keeper off`, and why the input needs no Schmitt trigger.
