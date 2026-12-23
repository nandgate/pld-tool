# scanner

One lit LED sweeping back and forth along a row of eight, with a knob that
sets the speed: from a blur to a slow walk.

It is `variable_blinky` with seven more LEDs: the same reset, the same knob on
DIP 5, and the first LED on the same pin.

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
| 6 to 13 | `led[0]` to `led[7]` | each: 1 kΩ, then an LED's anode; the LED's cathode to GND |

- **The pot** is used as a variable resistor: its wiper and one end.
- **The 1 kΩ in series with it** sets the fastest speed. It also stops the pin
  shorting 5 V to GND when the pot is turned to zero.
- **Reset** needs its 10 kΩ: the CPLD has no pull-up resistors.

## Build and run

`make`, then `make program` with the Nano on the breakout's JTAG pins.

**Press the reset button after programming.** The LEDs stay dark until you do:
the flip-flops power up at 0, and only reset lights `led[0]`.

Then turn the knob to set the speed. Reset at any time sends the light back to
`led[0]`.

## How it works

The knob makes ticks, as in `variable_blinky`:

- **Discharge:** the pin drives low for 256 clocks, emptying the capacitor.
- **Charge:** the pin lets go, and the pot charges the capacitor. The tick ends
  when the pin first reads high. More resistance, longer tick.

The light moves one LED every 64 ticks:

- **Path:** `led[0]` up to `led[7]`, back down to `led[0]`, and again. Each end
  is lit once per sweep.
- **State:** the eight LED outputs are the flip-flops themselves, with one of
  them set, plus a direction flip-flop. Reset sets `led[0]` and the direction
  to up.

`scanner.v` has the logic. `make sim` runs `scanner_tb.v`, which models the
capacitor, follows the light for 30 steps, and checks the time per step at
two knob settings.
