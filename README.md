# PLD tool — Verilog to a programmed CPLD or GAL

An open flow from Verilog to a programmed part:

- **ATF1504AS** and **ATF1502AS** CPLDs (TQFP44), programmed over JTAG by an
  Arduino Nano ([`svf_player/`](svf_player/README.md));
- **GAL16V8 / 20V8 / 22V10** (GAL… or ATF… parts), programmed in a TL866II+.

`make test` plays test vectors at the programmed part in the TL866II+ socket,
with expectations from the RTL's own simulation.

Developed and tested on macOS. Nothing in it is macOS-specific, but it has not
been run on Linux; Windows would need WSL. Below, **the host** is your computer,
outside the Docker container.

## Setup

1. **Docker** (Docker Desktop on macOS, Docker Engine on Linux). Yosys, iverilog
   and the fitter run in its image; you don't install them.
2. Build the image: `docker/yosys.sh build`.
3. Set `PLD_TOOL` to this repo's path in your shell's startup file
   (`~/.zshrc`, `~/.bashrc`): `export PLD_TOOL=/path/to/this/repo`.
4. For the hardware targets only:
   - ATF15xx `make program` / `make verify`: the Nano —
     [`svf_player/README.md`](svf_player/README.md), "Setup".
   - GAL `make program`, and `make test`:
     [minipro](https://gitlab.com/DavidGriffith/minipro) and the TL866II+
     (`brew install minipro` on macOS; on Linux, build it from source).

## A project

A folder anywhere, holding all of its own files (the build container sees only
that folder and this repo):

```
<top>.v        the design
<top>_tb.v     testbench (optional; `make sim` and `make test` need it)
<top>.pins     the pin map
Makefile
```

The `Makefile`, in full:

```make
TOP := <top>
include $(PLD_TOOL)/synth/project.mk
```

Settings such as `DEVICE := ATF22V10C` go above the include; the header of
[`synth/project.mk`](synth/project.mk) lists them.

A `<top>.pins` for an ATF15xx (TQFP44 pin numbers):

```
A      14   in
CLK    37   clk
Q[0]   25   out
```

Roles, attributes, options and legal pins: [`synth/atf15xx/README.md`](synth/atf15xx/README.md).
The GAL format is smaller: [`synth/gal/README.md`](synth/gal/README.md).

## Commands

Typed on the host, in the project folder. Builds run in a fresh container;
`program`, `verify` and `test` run on the host.

```
make            simulate (if there is a testbench) and build the programming files in build/
make program    program the part (ATF15xx through the Nano, GAL in the TL866)
make verify     check the part holds this build, without writing it
make test       play the design's vectors at the part in the TL866 socket
make help       every target
```

Run the ATF15xx at the same logic level as the Arduino that programs it.

## Testing on the part

The testbench writes the expectations to `build/<top>.truth`: one row per
step, the driven pins, a space, the output pins, in `.pins` order; `1`, `0`,
or `z` for hi-Z. `tests/loopback` is a combinational example,
`examples/counter` a sequential one (`TEST_ARGS := --sequential`). The format,
and how to program a board in the socket, are in
[`synth/atf15xx/README.md`](synth/atf15xx/README.md).

## Checking the tool

With the container running (`docker/yosys.sh start`), from the repo root. The
fitter's gates check every project in the repo, so build them all first (about
a minute):

```
for d in examples/*/ tests/*/; do make -C $d; done
python3 synth/atf-fit/test/suite.py                                        # the fitter
docker exec yosys-dev bash -lc 'cd /share/synth/gal && bash test/gates.sh'  # the GAL flow
python3 synth/atf15xx/test_logicic.py                                      # socket vectors
docker exec yosys-dev bash -lc 'cd /share && python3 synth/atf15xx/test_pinsfile.py'
python3 synth/test_project_mk.py                                           # make
python3 synth/test_refs.py                                                 # references
```

## Layout

```
synth/project.mk   the build; every project includes it
synth/atf-fit/     the ATF15xx fitter
synth/atf15xx/     pin files, socket test, sim cells
synth/gal/         the GAL flow
synth/program/     programming scripts
svf_player/        the Arduino Nano JTAG player
boards/            board pin maps
docker/            the image
examples/          example projects: counter, alu (ATF1504AS), dk3gate (ATF1502AS),
                   gal_counter (GAL22V10); and for the breakout on a breadboard:
                     blinky           an LED
                     variable_blinky  an LED with a speed knob
                     dimmer           an LED with a brightness knob
                     scanner          a light sweeping along eight LEDs
                     bargraph         eight LEDs showing the knob's position
                     button_counter   counts presses, debouncing on or off
tests/             the fitter's regression designs, one project each
```

## Licence

MIT ([`LICENSE`](LICENSE)), except the files from
[prjbureau](https://github.com/whitequark/prjbureau), which keep its own
permissive licence (Copyright (C) 2019-2020 whitequark):
`synth/atf-fit/database.json`, `synth/atf-fit/templates/*.jed` and
`synth/atf15xx/cells_sim.v` (its cell models, with the NOR output nets
corrected). The fitter is built on prjbureau's device database.
