# synth/gal — the GAL flow

Verilog to a programmed GAL16V8, GAL20V8 or GAL22V10 (or the ATF parts with the
same fuse maps), programmed and tested in a TL866II+. A GAL is a full crossbar,
so there is no routing: each output is a sum-of-products cover in one macrocell.

## In a project

An ordinary project (see the top-level README) whose Makefile names the part
exactly as `minipro -l` spells it — the name selects the programming algorithm,
and a wrong one writes, verifies, and then behaves wrong:

```
TOP := <top>
DEVICE := ATF22V10C
include $(PLD_TOOL)/synth/project.mk
```

`make` builds `build/<top>.jed`, the test vectors and the fit report
`build/<top>-fit.txt`. `examples/gal_counter` is an example.

The pin file is `<signal> <pin> in|out|io|clk`, device pin numbers, one bus bit
per row (`a[0]` is the LSB); the clock is pin 1:

```
clk    1  clk
a[0]   2  in
y[0]  14  out
```

## What it supports

All three families: combinational outputs up to the cell's product terms (8 to
16 on the 22V10, 8 on the 16V8/20V8, 7 with an output enable); tri-state outputs
with a one-term enable; bidirectional `io` pins; rising-edge D flip-flops on the
pin-1 clock, with clock enables and synchronous resets folded into the D logic.
Unused cells cannot drive, so unused pins float. A flip-flop driving a bus pin
the design also reads needs an output pin of its own; the bus pin is then a
tri-state copy of it.

GAL22V10 only: registered and combinational outputs mix freely; an asynchronous
reset or set, active-high or active-low (the global AR term, shared by every
flip-flop); a synchronous preset (the global SP term); a registered output with its own enable; any cell
pin as an input; `--sig` for the user signature.

GAL16V8/20V8: the mode is chip-wide — simple (always driven, 8 terms), complex
(any tri-state output: 7 terms plus an enable) or registered (any flip-flop;
registered outputs share the /OE pin, 11 on the 16V8, 13 on the 20V8).

Anything the part cannot do is refused by name: asynchronous controls on a
16V8/20V8, a falling-edge clock, a second clock, a latch, a memory, a control
wider than one product term, more terms than the cell holds.

## The socket test

`make test` plays vectors at the part and checks every pin; the expectations
come from the RTL netlist, never from the fuse map, and `make` stops if any
disagrees with the RTL simulated in iverilog (`rtlcheck.py`). Unused macrocell
pins are expected to float.

Registers power up unknown, so the vectors start by asserting the design's
asynchronous reset or synchronous preset; a design with neither leaves its
registered pins unchecked, with a warning naming them. Two `TEST_ARGS` options:

- `--clock-walk N` adds N clock pulses with the inputs held low, for a state
  machine with few inputs (a free-running counter has nothing to sweep).
- `--sequential` plays the trace the testbench writes to `build/<top>.truth`,
  in the format of `synth/atf15xx/README.md`, "The socket test" (`io` rows are
  refused). [`test/cntr_tb.v`](test/cntr_tb.v) is the template.

A new part, or a changed vector generator: run `test/hwtest` first (16V8 and
20V8: `hwtest16`, `hwtest20`). Its four outputs are four different functions, so
a stuck, swapped or bridged pin is unambiguous.

Every write prints `Warning! JED file doesn't match the selected device!`; it
concerns the device note only. The ATF22V10C's power-down mode is not
supported.

## Gates

```
docker exec yosys-dev bash -lc 'cd /share/synth/gal && bash test/gates.sh'   # the container
python3 test/silicon_gate.py --device GAL16V8 --part GAL16V8D                # host, part in the socket
```

`test/silicon_gate.py` programs each of its designs on a real part, reads it
back and plays its vectors; one family per run, `--part` the exact part name,
`--build-only` to stop before programming. `test/mutsweep.py` breaks the device
descriptors one thing at a time and requires the gates to catch each.
`oracle/build_oracle.sh` compares the fuse maps with GALasm's; `oracle/` holds
its inputs and reference outputs.

## Files

- `front.py` (+ `synth_sop.ys`) — Yosys: one two-level sum of products per output.
- `assemble.py` — that + the pin file -> `.jed`, and the fit report (`fitreport.py`).
- `logicic.py` — the socket test vectors.
- `rtlcheck.py` — those vectors, checked against the RTL in iverilog.
- `verify.py` — `.jed` -> boolean functions, checked against the RTL or another `.jed`.
- `devices/` — one fuse-map descriptor per family, registered in
  `devices/__init__.py`; `gal22v10.py` describes the interface.
- `test/` — the test designs and the gates.
