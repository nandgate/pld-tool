# blinky

An LED that blinks about once a second: the smallest design that does
something you can see.

## Parts

- the ATF1504AS breakout, with its oscillator jumper fitted (the clock is
  DIP 38), and the Arduino Nano that programs it (`svf_player/`)
- an LED
- a push button
- resistors: 1 kΩ, 10 kΩ

## Wiring

Pins are the breakout's DIP numbers. 5 V and GND are the breakout's supply.

| DIP | signal | wire it to |
|---|---|---|
| 3 | `rst_n` | 10 kΩ to 5 V, and the push button to GND |
| 6 | `led` | 1 kΩ, then the LED's anode; the LED's cathode to GND |

Reset needs its 10 kΩ: the CPLD has no pull-up resistors.

## Build and run

`make`, then `make program` with the Nano on the breakout's JTAG pins. The LED
is on for 0.52 s and off for 0.52 s. Press the button to reset: the LED goes
off and starts again.

## How it works

A 22-bit counter runs from the 4 MHz clock. Its top bit changes state every
2^21 clocks, 0.52 s, and that bit drives the LED. `blinky.v` has the logic.

`make sim` runs `blinky_tb.v`, which checks both halves of the blink to the
clock.

`variable_blinky` adds a knob to set the rate.
