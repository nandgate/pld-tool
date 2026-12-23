# variable_blinky

An LED that blinks, with a knob that sets how fast. The knob is a
potentiometer charging a capacitor, timed by the CPLD on one pin: a 555-style
timer with the CPLD standing in for the 555.

It is `blinky` with a knob: the same wiring, plus the pot and capacitor on
DIP 5.

## Parts

- the ATF1504AS breakout, with its oscillator jumper fitted (the clock is
  DIP 38), and the Arduino Nano that programs it (`svf_player/`)
- a 100 kΩ potentiometer
- a 0.1 µF capacitor
- an LED
- a push button
- resistors: 1 kΩ (two), 10 kΩ

## Wiring

Pins are the breakout's DIP numbers. 5 V and GND are the breakout's supply.

| DIP | signal | wire it to |
|---|---|---|
| 3 | `rst_n` | 10 kΩ to 5 V, and the push button to GND |
| 5 | `knob` | the 0.1 µF capacitor to GND, and 1 kΩ in series with the pot to 5 V |
| 6 | `led` | 1 kΩ, then the LED's anode; the LED's cathode to GND |

- **The pot** is used as a variable resistor: its wiper and one end.
- **The 1 kΩ in series with it** sets the fastest rate. It also stops the pin
  shorting 5 V to GND when the pot is turned to zero.
- **Reset** needs its 10 kΩ: the CPLD has no pull-up resistors.

## Build and run

`make`, then `make program` with the Nano on the breakout's JTAG pins. Turn the
knob; press the button to reset.

## How it works

One tick of the knob:

- **Discharge:** the pin drives low for 256 clocks (64 µs), emptying the
  capacitor.
- **Charge:** the pin lets go, and the pot charges the capacitor. The tick ends
  when the pin first reads high. More resistance, longer tick.

The LED changes state every 128 ticks. `variable_blinky.v` has the logic.

- **The pin is open drain:** `assign knob = charging ? 1'bz : 1'b0;`. It
  drives low or lets go, never high. In `variable_blinky.pins` its role is `io`: the same
  pin is driven and read.
- **`set keeper off`:** the bus keeper holds a released pin at the level it
  last drove, which would hold the capacitor low.
- **No hysteresis:** the CPLD's inputs have no Schmitt trigger, so the pin may
  chatter as the capacitor passes the threshold. Only the first high reading
  counts, through a two-flip-flop synchroniser, and the design is
  discharging again before any chatter matters.

`make sim` runs `variable_blinky_tb.v`, which models the capacitor and checks the LED's
rate at three knob settings.
