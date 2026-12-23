#!/usr/bin/env python3
"""Silicon gate — run the whole GAL suite on a REAL part. No third party.

This is the gate that matters, and the one the flow is converging on: GALasm and
the Atmel fitter are being removed, so a diff against them is scaffolding, not
proof. A programmed chip is the reference.

Each design gets BOTH checks the programmer can make, and they are different
things:

  minipro -w <jed>                  STRUCTURAL. Writes the fuse map and reads it
                                    back, so it answers "did the bits I computed
                                    actually land in the part?"
  minipro -p NAME -T --logicic ...  BEHAVIOURAL. Drives per-pin vectors and
                                    compares measured levels, so it answers
                                    "does the part DO what the RTL says?"

A fuse map can verify perfectly and still behave wrong (the bits landed, the
meaning was wrong) — that is exactly the class of error every model-vs-model check
in this repo is blind to. Both are required to pass.

Runs on the HOST: minipro talks to USB and is not in the container. The build step
needs Yosys, so it is dispatched to the container unless yosys is native.

    python3 test/silicon_gate.py                 # whole suite
    python3 test/silicon_gate.py cntr aset       # named designs only
    python3 test/silicon_gate.py --no-build      # reuse build/ as-is

Exit status is nonzero if any design fails either check.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

GAL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GAL))
import devices  # noqa: E402
BUILD = GAL / "build"
CONTAINER = "yosys-dev"
# The physical part currently in the socket, per family. `--part` overrides.
DEFAULT_PART = {"GAL22V10": "ATF22V10C", "GAL16V8": "ATF16V8C",
                "GAL20V8": "GAL20V8B"}

# (top, source, pins, device, clock_walk). `device` is the fuse-map descriptor and
# also selects which family the design belongs to; the part name is what the
# programmer is told, and the two are the same silicon.
DESIGNS = [
    ("hwtest",   "test/hwtest.v",   "test/hwtest.pins",   "GAL22V10", 0),
    ("decode2",  "test/decode2.v",  "test/decode2.pins",  "GAL22V10", 0),
    ("parity5",  "test/parity5.v",  "test/parity5.pins",  "GAL22V10", 0),
    ("probe22",  "test/probe22.v",  "test/probe22.pins",  "GAL22V10", 0),
    ("probe22n", "test/probe22n.v", "test/probe22n.pins", "GAL22V10", 0),
    ("reg22",    "test/reg22.v",    "test/reg22.pins",    "GAL22V10", 4),
    ("arst",     "test/arst.v",     "test/arst.pins",     "GAL22V10", 10),
    ("aset",     "test/aset.v",     "test/aset.pins",     "GAL22V10", 4),
    ("arstn",    "test/arstn.v",    "test/arstn.pins",    "GAL22V10", 10),
    ("asetn",    "test/asetn.v",    "test/asetn.pins",    "GAL22V10", 4),
    ("sp",       "test/sp.v",       "test/sp.pins",       "GAL22V10", 4),
    ("regio",    "test/regio.v",    "test/regio.pins",    "GAL22V10", 4),
    ("regpad",   "test/regpad.v",   "test/regpad.pins",   "GAL22V10", 0),
    ("cntr",     "test/cntr.v",     "test/cntr.pins",     "GAL22V10", 18),
    ("fbex22",   "test/fbex22.v",   "test/fbex22.pins",   "GAL22V10", 0),

    # GAL16V8 / ATF16V8C. The V8 has a chip-wide mode (SYN/AC0) the 22V10 lacks
    # entirely, so simple / complex / registered are three distinct fuse layouts
    # rather than per-macrocell choices -- worth running as three groups.
    ("probe16",     "test/probe16.v",     "test/probe16.pins",     "GAL16V8", 0),
    ("dec16",       "test/dec16.v",       "test/dec16.pins",       "GAL16V8", 0),
    ("hwtest16",    "test/hwtest16.v",    "test/hwtest16.pins",    "GAL16V8", 0),
    ("cplxp",       "test/cplxp.v",       "test/cplxp.pins",       "GAL16V8", 0),
    ("cplx1",       "test/cplx1.v",       "test/cplx1.pins",       "GAL16V8", 0),
    ("fbex",        "test/fbex.v",        "test/fbex.pins",        "GAL16V8", 0),
    ("regp",        "test/regp.v",        "test/regp.pins",        "GAL16V8", 6),
    ("regmix",      "test/regmix.v",      "test/regmix.pins",      "GAL16V8", 6),
    ("regfb",       "test/regfb.v",       "test/regfb.pins",       "GAL16V8", 6),
    # cnt3 is deliberately ABSENT: no reset, so no vector set can put it in a
    # known state and any file generated for it checks nothing. cnt3r is the
    # testable version (sync reset folded into the D cone).
    ("cnt3r",       "test/cnt3r.v",       "test/cnt3r.pins",       "GAL16V8", 10),
    ("demux_latch", "test/demux_latch.v", "test/demux_latch.pins", "GAL16V8", 4),
    ("regpad16",    "test/regpad16.v",    "test/regpad16.pins",    "GAL16V8", 0),

    # GAL20V8. Shares the _galv8 core with the 16V8 but has its own pin map,
    # feedback columns and OLMC range -- specifics only ever checked vs GALasm.
    ("probe20",  "test/probe20.v",  "test/probe20.pins",  "GAL20V8", 0),
    ("cfb20",    "test/cfb20.v",    "test/cfb20.pins",    "GAL20V8", 0),
    ("reg20",    "test/reg20.v",    "test/reg20.pins",    "GAL20V8", 6),
    ("hwtest20", "test/hwtest20.v", "test/hwtest20.pins", "GAL20V8", 0),
    ("cnt20r",   "test/cnt20r.v",   "test/cnt20r.pins",   "GAL20V8", 10),
    ("regpad20", "test/regpad20.v", "test/regpad20.pins", "GAL20V8", 0),
]


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(GAL), **kw)


def in_container(script):
    """Run a build step where Yosys is. Native if available, else the container."""
    if shutil.which("yosys") or shutil.which("yowasp-yosys"):
        return sh(["bash", "-lc", script])
    return sh(["docker", "exec", CONTAINER, "bash", "-lc",
               f"cd /share/synth/gal && {script}"])


def build(top, src, pins, device, walk, part, extra=""):
    walk_arg = (f"--clock-walk {walk}" if walk else "") + (f" {extra}" if extra else "")
    r = in_container(
        f"python3 front.py --top {top} {src} -o build >/dev/null && "
        f"python3 assemble.py build/{top}.json {pins} --top {top} "
        f"  --device {part} --sig {top.upper()[:8]} -o build/{top}.jed >/dev/null && "
        f"python3 logicic.py build/{top}.json {pins} --top {top} "
        f"  --device {device} {walk_arg} -o build/{top}.logicic.xml && "
        f"python3 rtlcheck.py build/{top}.logicic.xml {pins} "
        f"  --json build/{top}.json --top {top} {src}")
    return r.returncode == 0, r.stdout + r.stderr


# Which programmer writes which part. This is the PROGRAMMING step's business,
# kept here and in project.mk -- never in a device descriptor, which describes
# the part alone. Every part here is written by minipro, from PATH.
def programmer(part):
    """(minipro binary, part name) that writes `part`."""
    return ("minipro", part)


def program(top, part):
    """STRUCTURAL check: write the fuse map and read it back."""
    tool, name = programmer(part)
    r = sh([tool, "-p", name, "-w", f"build/{top}.jed"])
    out = r.stdout + r.stderr
    return ("Verification OK" in out), out


def logic_test(top):
    """BEHAVIOURAL check: drive the vectors and compare measured levels."""
    r = sh(["minipro", "-p", top.upper(), "-T", "--logicic",
            f"build/{top}.logicic.xml"])
    out = r.stdout + r.stderr
    if "Logic test successful" in out:
        return True, ""
    # Keep the failing rows: minipro marks a bad pin with '-' next to the
    # EXPECTED token. The pins are binary, so a mark means the measured level was
    # the complement -- the device's real behaviour is recoverable from this.
    rows = [ln for ln in out.splitlines() if "-" in ln and ":" in ln]
    return False, "\n".join(rows[:24]) or out[-800:]


def vector_stats(top):
    """(vectors, asserted levels) in a staged .logicic.xml.

    The second number is the one that matters. minipro only checks pins carrying
    an L or an H token; a file that drives inputs but asserts no output level
    passes vacuously, so staging refuses to call a zero-assertion file staged.
    """
    xml = (BUILD / f"{top}.logicic.xml").read_text()
    rows = [ln.split(">", 1)[1].split("<", 1)[0]
            for ln in xml.splitlines() if "<vector" in ln]
    return len(rows), sum(tok in ("L", "H") for r in rows for tok in r.split())


def stage(todo, part_override):
    """Build the .jed + vector files and stop, for a part that isn't here yet."""
    print(f"staging {len(todo)} designs\n")
    print(f"  {'design':<13} {'part':<11} {'vectors':>7} {'asserts':>8}")
    print(f"  {'-'*13} {'-'*11} {'-'*7} {'-'*8}")
    bad = []
    for top, src, pins, device, walk, *extra in todo:
        part = part_override or DEFAULT_PART[device]
        ok, out = build(top, src, pins, device, walk, part, *extra)
        if not ok:
            why = "UNTESTABLE" if "UNTESTABLE" in out else "BUILD FAILED"
            print(f"  {top:<13} {part:<11} {why}")
            bad.append((top, out[-600:]))
            continue
        vecs, asserts = vector_stats(top)
        flag = "" if asserts else "   <- VACUOUS, checks nothing"
        print(f"  {top:<13} {part:<11} {vecs:>7} {asserts:>8}{flag}")
        if not asserts:
            bad.append((top, "vector file asserts no output level"))
    print()
    if bad:
        for top, detail in bad:
            print(f"--- {top} ---\n{detail}\n")
        print(f"staging: {len(bad)}/{len(todo)} FAILED")
        return 1
    print(f"staging: {len(todo)}/{len(todo)} ready in {BUILD} "
          f"-- run without --build-only once the part is in the socket")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("designs", nargs="*", help="subset to run (default: all)")
    ap.add_argument("--device", help="run only this family, e.g. GAL16V8")
    ap.add_argument("--part", help="override the programmer's part name")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--build-only", action="store_true",
                    help="stage build/<top>.jed + .logicic.xml and stop; no "
                         "programmer needed, so it may span families")
    a = ap.parse_args()

    todo = [d for d in DESIGNS if not a.designs or d[0] in a.designs]
    if a.device:
        todo = [d for d in todo if d[3] == a.device.upper()]
    fams = {d[3] for d in todo}
    # One socket holds one part, so a run that touches the programmer must name
    # one family. Staging writes files and touches nothing physical.
    if len(fams) > 1 and not a.part and not a.build_only:
        sys.exit("silicon_gate: designs span "
                 f"{', '.join(sorted(fams))} but only ONE part is in the socket. "
                 f"Pick a family with --device, e.g. --device GAL16V8.")
    unknown = set(a.designs) - {d[0] for d in DESIGNS}
    if unknown:
        sys.exit(f"silicon_gate: unknown design(s): {', '.join(sorted(unknown))}")
    if a.build_only and a.no_build:
        sys.exit("silicon_gate: --build-only and --no-build are contradictory.")
    if not shutil.which("minipro") and not a.build_only:
        sys.exit("silicon_gate: minipro not on PATH. This runs on the HOST, not "
                 "in the container -- the programmer is a USB device.")

    if a.build_only:
        sys.exit(stage(todo, a.part))

    part = a.part or DEFAULT_PART[next(iter(fams))]
    print(f"silicon gate: {len(todo)} designs on a real {part}\n")
    print(f"  {'design':<11} {'fuse map':<12} behaviour")
    print(f"  {'-'*11} {'-'*12} {'-'*9}")
    failures = []
    for top, src, pins, device, walk, *extra in todo:
        if not a.no_build:
            ok, out = build(top, src, pins, device, walk, part, *extra)
            if not ok:
                # An UNTESTABLE design is not a build error: the flow is fine, the
                # design simply cannot be put in a known state from its pins, so no
                # vector set can check it. Say which, because "PASS" on a vacuous
                # file is the one result that looks like success and is not.
                why = "UNTESTABLE" if "UNTESTABLE" in out else "BUILD FAILED"
                print(f"  {top:<11} {why}")
                failures.append((top, out[-600:]))
                continue
        wrote, wout = program(top, part)
        tested, tout = (logic_test(top) if wrote else (False, "not programmed"))
        print(f"  {top:<11} {'verified' if wrote else 'FAILED':<12} "
              f"{'PASS' if tested else 'FAIL'}")
        if not (wrote and tested):
            failures.append((top, tout if wrote else wout[-600:]))

    print()
    if failures:
        for top, detail in failures:
            print(f"--- {top} ---\n{detail}\n")
        print(f"silicon gate: {len(failures)}/{len(todo)} FAILED")
        sys.exit(1)
    print(f"silicon gate: {len(todo)}/{len(todo)} passed "
          f"(fuse map verified AND behaviour audited on a real part)")


if __name__ == "__main__":
    main()
