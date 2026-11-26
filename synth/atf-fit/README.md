# atf-fit — open ATF1502AS / ATF1504AS fitter

A Yosys netlist plus a `.pins` file in; a JEDEC fuse map (`.jed`) and a fit report
out, the same every run. `make` in a project runs it; this page is for working
on the fitter. Pure stdlib Python, except that `solver.py` (and so `fit.py`)
needs `z3`, which is in the container.

```
python3 test/suite.py               # every gate (host, container running)
python3 test/suite.py pack          # the gates whose name contains "pack"
python3 fit.py build/top.words.json top.pins -o build/top.jed    # container
```

A design that cannot be placed is reported as UNSAT with the reason.

## Files

- `fit.py` — the CLI: pack → place and route → assemble → `.jed` + fit report.
- `words.py` — the word-level front end (after `../atf15xx/synth_word.ys`): a
  counter is still a counter when the packer sees it.
- `pack.py` — netlist + `.pins` → covers, registers, enables, pads, shared nodes.
- `solver.py` — place and route (z3), routing checked by `router.py`.
- `goe.py` — the six global output-enable nets.
- `assemble.py` — a placement → a complete fuse map, from the erased template.
- `model.py` — the device over `database.json`, including `_DB_PATCHES`: the
  fields prjbureau's database lacks for MC46 (pin 25).
- `jesd.py` — JEDEC read and write.
- `verify.py` — decodes a fuse map back to logic; shares no code with the packer.
- `jedwalk.py`, `rtl_oracle.py` — check a fuse map against the RTL.
- `fitreport.py` — the fit report.
- `fixture_bench.py` — puts a `designs/` fixture on a part in the socket.
- `roundtrip.py` — model checks on a `.jed`.
- `database.json`, `templates/*.jed` — prjbureau's device database and
  erased-device fuse maps.
- `designs/` — small fixtures the gates fit. `test/` — the gates, one per file.

## Fit settings

A project sets these as `FIT_ENV` in its Makefile; most need none
(`tests/spichip/Makefile` uses the first four).

| Variable | Effect |
|---|---|
| `ATF_FIT_WFC_DUAL=1` | publish a shared cube as a foldback column readable by either face |
| `ATF_FIT_CONSTRUCTIVE=1` | the constructive placer, which can replicate a column into each block that reads it |
| `ATF_FIT_RESTARTS=N` | the constructive placer's restarts (default 40) |
| `ATF_FIT_FB_TRIES=N` | keep the best of N foldback-publisher picks |
| `ATF_FIT_TIMEOUT=<sec>` | bound each solver call |
| `ATF_FIT_VERBOSE=1` | report progress |
