#!/usr/bin/env python3
"""The socket vectors of every silicon-gate design, checked against its RTL.

logicic.py takes its expectations from the assembler's model of a design, the
model the fuse map is built from. rtlcheck.py takes them from the RTL in
iverilog. Every design in silicon_gate.DESIGNS is built as the silicon gate
builds it, and its vectors must agree with its RTL.

Guard: one expectation in regpad's vectors is flipped, and rtlcheck.py must
name that vector and pin. A check that cannot fail checks nothing.
"""

import re
import subprocess
import sys
from pathlib import Path

GAL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GAL / "test"))
from silicon_gate import DESIGNS  # noqa: E402

BUILD = GAL / "build"


def run(script, *args):
    p = subprocess.run([sys.executable, str(GAL / script), *map(str, args)],
                       capture_output=True, text=True, cwd=str(GAL))
    return p.returncode, p.stdout + p.stderr


def vectors(top, src, pins, device, walk, *extra):
    """Build top's socket vectors as silicon_gate.py does; (rc, output)."""
    rc, out = run("front.py", "--top", top, src, "-o", "build")
    if rc:
        return rc, out
    args = [f"build/{top}.json", pins, "--top", top, "--device", device,
            "-o", f"build/{top}.logicic.xml"]
    if walk:
        args += ["--clock-walk", walk]
    for e in extra:
        args += e.split()
    return run("logicic.py", *args)


def rtlcheck(top, src, pins, xml):
    return run("rtlcheck.py", xml, pins, "--json", f"build/{top}.json",
               "--top", top, src)


def main():
    BUILD.mkdir(exist_ok=True)
    print("rtl_check: socket vectors vs RTL")
    bad = []
    for d in DESIGNS:
        top, src, pins, device = d[:4]
        rc, out = vectors(*d)
        if rc == 0:
            rc, out = rtlcheck(top, src, pins, f"build/{top}.logicic.xml")
        print(f"  {'ok  ' if rc == 0 else 'FAIL'} {top} ({device})")
        if rc:
            bad.append((top, out))

    # Guard: flip vector 11's Q (pin 14) in regpad's vectors.
    xml = BUILD / "regpad.logicic.xml"
    text = xml.read_text()
    m = re.search(r'(<vector id="11">)([^<]*)(</vector>)', text)
    toks = m.group(2).split() if m else []
    if len(toks) < 14 or toks[13] not in "LH":
        bad.append(("guard", f"regpad vector 11 pin 14 is not an expectation: {toks}"))
    else:
        toks[13] = "L" if toks[13] == "H" else "H"
        bent = BUILD / "_regpad_bent.logicic.xml"
        bent.write_text(text.replace(m.group(0),
                                     f"{m.group(1)} {' '.join(toks)} {m.group(3)}"))
        rc, out = rtlcheck("regpad", "test/regpad.v", "test/regpad.pins", bent)
        ok = rc != 0 and "vector 11 pin 14" in out
        print(f"  {'ok  ' if ok else 'FAIL'} guard: a flipped expectation is caught")
        if not ok:
            bad.append(("guard", out))

    for top, out in bad:
        print(f"--- {top} ---\n{out.strip()[-1500:]}\n")
    n = len(DESIGNS) + 1
    print(f"rtl_check: {n - len(bad)}/{n} passed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
