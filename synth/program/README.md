# synth/program

Programming an ATF15xx over JTAG, on the host.

- `nano.sh program|verify <svf>` — what `make program` / `make verify` run: plays
  the SVF through the Arduino Nano ([`svf_player/`](../../svf_player/README.md)).
  `verify` plays only the readback compares, so nothing is written.
- `svf_verify_only.py` — makes that verify-only SVF: it keeps the IDCODE check and
  the readback vectors and drops the erase and program blocks, keyed on the
  `// ISC ...` markers `pb fuseconv` writes for every ATF15xx part.
- `program_atf.sh`, `verify_atf.sh`, `atdh1150usb.cfg` — the same with an
  ATDH1150USB and openocd (`brew install open-ocd`, `apt install openocd`), run
  directly: `synth/program/program_atf.sh build/<top>.atf-fit.svf`.

`make program SVF=<file>` programs another build and builds nothing. Only one
JTAG master at a time.
