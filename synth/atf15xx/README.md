# synth/atf15xx

Shared pieces of the ATF15xx flow. The fitter itself is `synth/atf-fit`.

- `synth_word.ys` — the front end `make` runs; `synth/atf-fit/words.py` lowers
  its word-level netlist for the packer.
- `synth_atf.ys` — an SOP front end (`abc -sop`), for the fitter's
  `designs/*/*.sop.json` fixtures.
- `pinsfile.py` — the one parser for `.pins` files and board maps; its docstring
  is the syntax reference. `pinspec.py` validates a `.pins` against the device
  and writes `build/<top>.pinspec.vh`. Gate: `test_pinsfile.py` (container).
- `logicic.py` — `build/<top>.truth` → the vector file `make test` plays.
  `powerhold.py` — holds a board in the socket powered while it is programmed.
  Gate: `test_logicic.py` (host).
- `techmap.v`, `cells_sim.v` — for gate-level simulation of a Yosys netlist
  mapped to prjbureau's cells. Use `cells_sim.v`, not prjbureau's `cells.v`:
  there every `NOR` cell drives `NQ` instead of its declared output `QN`, so a
  simulated netlist goes X wherever a NOR feeds it.

## The pin file (`<top>.pins`)

One row per signal, `<signal> <pin> <role> [attributes]`, plus `set` lines for
the whole device. A GAL `.pins` is a different format: [`../gal/README.md`](../gal/README.md).

| Role | Meaning | Legal pins (TQFP44) |
|------|---------|---------------------|
| `in` | input | any I/O pin |
| `out` | output; a tri-state output too (the enable comes from the RTL's `1'bz`) | any I/O pin |
| `io` | bidirectional (`inout`) | any I/O pin |
| `clk` | global clock | 35, 37, 40 |
| `clr` | global asynchronous clear | 39 |
| `test` | not placed: a pin only the socket test drives, such as pin 5 under `set pd1 on` | any pin the board brings out |

Every input needs a pin; outputs may be `auto`. The JTAG pins (1, 7, 26, 32)
and the power pins are never assignable.

| Attribute | Effect |
|-----------|--------|
| `opencol` | open-drain output (needs an external pull-up) |
| `lowpower` | low-power macrocell; +2.9 ns rising, +1.8 ns falling on a one-term path |
| `slew=slow` | slow output slew; about 1.2 ns later rising, 0.5 ns falling |

`pullup` and `schmitt` are refused: the part has neither.

| Option | Effect | Default |
|--------|--------|---------|
| `set keeper on/off` | bus keeper, chip-wide: an undriven pad holds its last level (weakly; any driver or pull resistor wins) | on |
| `set xor on/off` | the fitter may use the macrocell XOR for toggle flip-flops | on |
| `set foldback on/off` | the fitter may share logic through a cell's PT1 | on |
| `set pd1 on/off` | pin 5 becomes the power-down input; it must be otherwise unused | off |
| `set pd2 on/off` | the same on pin 19 | off |
| `set security on/off` | the fuse map cannot be read back | off |

`optimize off`, `jtag off` and `tpd` are refused by name.

The RTL can take counts from the pin file instead of restating them: include
`build/<top>.pinspec.vh` and use `PINSPEC_NUM_OUT` and its siblings.

A `board <name>` line before the first row makes the pin numbers that board's,
translated by `<name>-map.txt` beside the `.pins`, else `boards/<name>-map.txt`.
The projects in `tests/` use `board breakout`, a TQFP44-to-DIP40 adapter for
the TL866 socket: [ATF150x-breakout](https://github.com/nandgate/ATF150x-breakout).

## The socket test (`make test`)

The testbench writes `build/<top>.truth` (it runs inside `build/`, so it opens
plain `"<top>.truth"`): one row per step, the driven pins, a space, the `out`
pins, in `.pins` row order. Driven pins are the `in` and `test` rows, plus
`clk`/`clr` with `--sequential`. Outputs are `1`, `0` or `z` (hi-Z); `x` is not
checked. `#` starts a comment. An `io` pad is a column in both halves: `0`/`1`
where the tester drives it, `-` where it is checked, with a released (`z`) row
between.

`--sequential` plays the rows as ordered steps; minipro plays the list twice,
so a trace must end in the state it starts in. The socket's drivers reach only
about 3.4 V at a 5 V supply, and it cannot leave a pin floating.

The socket powers a board only while minipro runs. To program a board sitting in
the socket, hold power in the background first, then program:

```bash
python3 $PLD_TOOL/synth/atf15xx/powerhold.py --seconds 120 -o build/hold.xml
minipro -p POWERHOLD -T --logicic build/hold.xml &    # never kill it; let it end
make program
```

then, once the hold has ended, `make test`.
