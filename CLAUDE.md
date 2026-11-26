# CLAUDE.md

Conventions for working on this repo. How to use it, and the gates, are in
[`README.md`](README.md).

- The toolchain is in the `yosys-dev` image, not on the host. `docker/yosys.sh
  start` runs the container with this repo at `/share`; an edit to `docker/`
  needs `docker/yosys.sh rebuild`. prjbureau is at `/opt/prjbureau`.
- A project is its folder; nothing is configured on the make command line, and
  each value is stated once.
- An ATF15xx `.pins` is read only by `synth/atf15xx/pinsfile.py`; a GAL `.pins`
  only by `parse_pins` in `synth/gal/assemble.py`. Never add another parser.
- A board map cannot be checked by software: flip a row and the design is fitted
  and tested on the same wrong pin. Check an edit against the board.
- Expectations come from the RTL, never from a fuse map. The part is the final
  check.
- In the socket, `X` is not hi-Z (minipro plays the list pulled up, then down),
  and the park level (`--park`) is part of a result. Never kill a running power
  hold.
- The equivalence gates fit every project in the repo: run `make` in each first.
- Mutation-test a new gate: break what it guards, and it must fail. A gate that
  cannot check fails; it never skips.
- Comments say what and why; history belongs in git. Refuse unsupported input by
  name, never silently. State a fact once, where it is used.
