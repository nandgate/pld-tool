# button_counter

Counts presses of a button, in binary on eight LEDs, with debouncing switched
on or off by a pin. With it off, one press adds several: the button's contacts
bounce, and every bounce counts. With it on, one press adds one.

It uses `scanner`'s eight LEDs, and a second push button.

## Parts

- the ATF1504AS breakout, with its oscillator jumper fitted (the clock is
  DIP 38), and the Arduino Nano that programs it (`svf_player/`)
- eight LEDs
- two push buttons
- resistors: eight 1 kΩ, two 10 kΩ

## Wiring

Pins are the breakout's DIP numbers. 5 V and GND are the breakout's supply.

| DIP | signal | wire it to |
|---|---|---|
| 3 | `rst_n` | 10 kΩ to 5 V, and a push button to GND |
| 15 | `button` | 10 kΩ to 5 V, and the other push button to GND |
| 14 | `debounce` | 5 V for debouncing on, GND for off |
| 6 to 13 | `count[0]` to `count[7]` | each: 1 kΩ, then an LED's anode; the LED's cathode to GND |

- **`count[0]`, on DIP 6, is the lowest bit.**
- **Both buttons need their 10 kΩ:** the CPLD has no pull-up resistors.
- **DIP 14 must be wired** to one or the other. A switch between 5 V and GND
  works too.

## Build and run

`make`, then `make program` with the Nano on the breakout's JTAG pins.

- **Debouncing off** (DIP 14 to GND): press the button a few times. The count
  often jumps by more than one, on the press or on the release.
- **Debouncing on** (DIP 14 to 5 V): every press adds exactly one.
- The reset button sets the count back to 0.

How far it jumps depends on the button: some bounce a lot, some hardly at all.

## How it works

The part samples the button every clock, 4 million times a second, so it sees
every bounce.

- **Debouncing off:** each time the pin goes low, the count goes up.
- **Debouncing on:** a new level is believed only once the button has held it
  for 2^16 clocks (16.4 ms). A counter measures how long the button has
  differed from the believed level, and goes back to 0 whenever it agrees
  again. Bounces last a few milliseconds, so they never get that far.
- **Either way, a press counts when it is believed,** not when the button is
  let go. With debouncing on, that is 16.4 ms after the contacts settle.

The button goes through two flip-flops before anything else reads it: a
synchroniser, because the button changes at any moment, not in step with the
clock.

`button_counter.v` has the logic. `make sim` runs `button_counter_tb.v`, which
models a bouncing button and checks the count in both modes, including
presses just under and just over the hold time.
