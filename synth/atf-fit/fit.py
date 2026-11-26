#!/usr/bin/env python3
"""atf-fit CLI — Yosys ``$sop`` netlist + ``.pins`` → ATF1502AS/ATF1504AS ``.jed``.

The whole flow end to end: pack the netlist into a design,
jointly place+route it (z3), assemble the fuse map, optionally self-check by
decoding the bits back to their logic cover, and write the ``.jed`` (feed it to
``pb fuseconv`` for an ``.svf`` to program) and, beside it, the fit report
``<top>-fit.txt`` (`fitreport.py`: pinout, placement, per-block usage), where
``<top>`` is the ``.jed``'s stem less the flow's ``.atf-fit`` tag.

    python3 fit.py build/maj3.sop.json maj3.pins -o build/maj3.jed

Handles combinational, registered (incl. async-reset and XOR self-toggle counters),
tri-state and `io` designs, buried nodes, and wide cones (cascade). A design that
cannot be placed+routed is reported as a provable UNSAT, not a crash.
"""

import argparse
import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# DETERMINISM: fix the hash seed before anything else is imported.
#
# Set iteration order depends on Python's hash seed, and it reaches the z3 model
# wherever a set decides the order constraints are asserted. A different order
# gives a different, equally valid model -- a different bitstream from the same
# input. The solver sorts at those sites; this re-exec is the backstop for any
# it misses. The seed is read at interpreter start, hence the re-exec.
#
# Set PYTHONHASHSEED yourself (to anything, including "random") to opt out.
if os.environ.get("PYTHONHASHSEED") is None:
    os.environ["PYTHONHASHSEED"] = "0"
    os.execv(sys.executable, [sys.executable] + sys.argv)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atf15xx"))

import fitreport
import jesd
import pinsfile
from assemble import assemble_logic
from model import Device
from pack import PackError, pack
from solver import PlaceRouteUnsat, place_and_route
from verify import decode_cover


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netlist", help="Yosys $sop netlist JSON: build/<top>.words.json "
                    "from words.py (what make atf-fit passes), or synth_atf.ys's output "
                    "(the gates' fixtures)")
    ap.add_argument("pins", help="the design's .pins file")
    ap.add_argument("-o", "--out", type=Path, required=True, help="output .jed")
    ap.add_argument("--device", default="ATF1504AS")
    ap.add_argument("--package", default="TQFP44")
    args = ap.parse_args(argv)

    dev = Device(args.device, package=args.package)
    try:
        design = pack(args.netlist, args.pins,
                      device=args.device, package=args.package)
        placement = place_and_route(dev, design)
    except (PackError, PlaceRouteUnsat) as e:
        # Not fitting is an answer, not a crash: the reason, and exit 1.
        print(f"fit {args.netlist}: DOES NOT FIT -- {e}", file=sys.stderr)
        return 1
    fuses = assemble_logic(dev, placement)

    cover = decode_cover(dev, fuses)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # `set security on` is the JEDEC G field, not a fuse — see `jesd.write_jed`.
    secure = design.get("options", {}).get("security") == "on"
    args.out.write_bytes(jesd.write_jed(
        fuses, design_spec=f"atf-fit {args.out.stem}", device=args.device,
        security=secure
    ).encode("latin-1"))

    # The fit report, from the placement (what the fitter intended); its
    # numbers are cross-checked against a fuse decode by test/test_fitreport.py.
    report_path = args.out.with_name(
        args.out.stem.removesuffix(".atf-fit") + "-fit.txt")
    report_path.write_text(fitreport.render(
        fitreport.build(dev, design, placement, pinsfile.load(args.pins)),
        args.out.stem))

    print(f"fit {args.netlist} -> {args.out}  (QF{len(fuses)}, "
          f"*C={jesd.fuse_checksum(fuses):04X}"
          + (", SECURITY SET — the fusemap will not read back" if secure else "")
          + ")")
    opts = design.get("options", {})
    if opts:
        print("  options: " + ", ".join(f"{k}={v}" for k, v in sorted(opts.items())))
    for o, spec in design["outputs"].items():
        mc = placement["outputs"][o]["mc"]
        pin = spec["pin"] if spec["pin"] is not None else "auto"
        reg = spec.get("registered") or {}
        tags = []
        if "clock_pin" in reg:
            tags.append(f"clk pin {reg['clock_pin']}")
        elif "ptclk" in reg:
            tags.append(f"pt-clk {reg['ptclk']['sig']}")
        tags += ["async-reset"] if reg.get("async_reset") else []
        tags += ["async-set"] if reg.get("async_set") else []
        tags += ["tri-state"] if spec.get("oe") else []
        tags += ["toggle"] if spec.get("toggle") else []
        tags += ["inverted"] if spec.get("invert") else []
        n = len(cover[mc])
        print(f"  {o}: pin {pin} -> {mc}  ({n} PT{'s' if n != 1 else ''}"
              f"{', ' + ', '.join(tags) if tags else ''})")
    print(f"  report: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
