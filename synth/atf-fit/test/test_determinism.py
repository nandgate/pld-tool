#!/usr/bin/env python3
"""Gate: the same netlist fits to the same bitstream, every time.

Set and frozenset-keyed-dict iteration order is Python-hash randomised; left
alone it reaches the emitted cover's term order, which decides which product-term
row each term lands on -- the same logic, a different fusemap, run to run. Every
such bitstream is correct, but a fuse-level diff only means something if the
output is stable.

What is checked:

* **A** — the same design, fitted FOUR times through the normal entry point,
  is byte identical every time. Four and not two: an order dependence can be
  ~50/50 per run, and a two-run gate catches it only about 1 time in 3.
* **B** — a control on the CHECKER: two DIFFERENT designs must compare unequal.
  Without it, A passes on a comparison that cannot see a difference at all.
* **C** — a fit does not depend on what was fitted before it in the same
  process. `cnt4` then `cnt5`, and `cnt5` then `cnt4`, fitted in ONE process,
  must each give the fuses that design's own fresh `fit.py` process gave in A.
  `make` fits one design per process, but the gates fit many, so without this a
  gate can test a different bitstream from the one `make` builds: z3's
  process-wide context keeps the earlier fit's terms.
  Mutation: with `solver.place_and_route`'s context reset deleted, C fails.

**What this gate deliberately does NOT check: seed independence.** `fit.py` pins
`PYTHONHASHSEED` and re-execs, so determinism rests on that backstop rather than
on the code being order-free. Two DIFFERENT seeds still diverge, because of one
known site — `pack._absorb`'s "ties keep input order" — left alone on purpose:
adding `_cube_key` as its tie-break makes the fit seed-independent but moves
fuses (12 on `designs/pt4`). If that is ever taken, strengthen A here to use two
different explicit seeds.

Run: ``python3 test/test_determinism.py``.
"""

import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

# cnt5 is the design that exposed the defect: small (7 cells, well under a second
# to fit) but the only one in designs/ carrying a foldback publisher, which is
# what gave its cover the tie that ordered differently run to run.
CASES = [("cnt5", "cnt5.words.json"), ("cnt4", "cnt4.words.json")]

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "atf15xx"))
import jesd                                                # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def fit(design, netlist, out):
    d = ROOT / "designs" / design
    r = subprocess.run(
        [sys.executable, str(ROOT / "fit.py"), str(d / netlist), str(d / f"{design}.pins"),
         "-o", str(out), "--device", "ATF1504AS"],
        capture_output=True, text=True, cwd=str(ROOT))
    if r.returncode != 0:
        print(f"      fit failed for {design}: {r.stderr.strip()[:200]}")
        return None
    return hashlib.sha256(out.read_bytes()).hexdigest()


def fuse_digest(fuses):
    return hashlib.sha256(bytes(fuses)).hexdigest()


def fit_in_one_process(designs):
    """C: fit ``designs`` one after another in ONE fresh process, under the
    hash seed `fit.py` would use, and return {design: fuse digest}."""
    env = {**os.environ, "PYTHONHASHSEED": os.environ.get("PYTHONHASHSEED", "0")}
    r = subprocess.run([sys.executable, __file__, "--in-one-process", *designs],
                       capture_output=True, text=True, cwd=str(ROOT), env=env)
    rows = [line.split() for line in r.stdout.splitlines()]
    got = {w[0]: w[1] for w in rows if len(w) == 2 and w[0] in designs}
    if r.returncode != 0 or set(got) != set(designs):
        print(f"      in-process fit failed: {r.stderr.strip()[-200:]}")
        return None
    return got


def _in_one_process(designs):
    """The child side of `fit_in_one_process`."""
    from assemble import assemble_logic
    from model import Device
    from pack import pack
    from solver import place_and_route
    for design in designs:
        d = ROOT / "designs" / design
        dev = Device("ATF1504AS", package="TQFP44")
        spec = pack(str(d / f"{design}.words.json"), str(d / f"{design}.pins"),
                    device="ATF1504AS", package="TQFP44")
        print(design, fuse_digest(assemble_logic(dev, place_and_route(dev, spec))),
              flush=True)
    return 0


def main():
    print(__doc__.splitlines()[0])
    ok = True
    with tempfile.TemporaryDirectory() as td:
        # ONE output path for both runs: fit.py writes the output FILENAME into
        # the .jed's first line, so fitting to a1.jed and a2.jed differs on line
        # 1 for every design on earth. The first version of the determinism
        # census did exactly that and reported 31 of 31 unstable -- it was
        # measuring its own harness.
        out = Path(td) / "same.jed"
        digests, fresh = {}, {}
        for design, netlist in CASES:
            # FOUR fits, not two. The defect this guards against was roughly a
            # coin flip per run, so a two-run gate misses it about half the time
            # -- measured: with the backstop disabled, a two-run version caught
            # the regression in only 1 of 3 attempts. Four runs per design across
            # two designs puts a miss in the low percent.
            runs = [fit(design, netlist, out) for _ in range(4)]
            if None in runs:
                ok &= check(False, f"{design}: fit failed")
                continue
            digests[design] = runs[0]
            fresh[design] = fuse_digest(jesd.read_jed(out.read_bytes())[0])
            uniq = sorted(set(runs))
            ok &= check(len(uniq) == 1,
                        f"{design}: {len(runs)} fits are byte identical "
                        f"({', '.join(u[:10] for u in uniq)})")

        # B -- the comparison is not blind.
        if len(digests) >= 2:
            a, b = list(digests.values())[:2]
            ok &= check(a != b,
                        "control: two DIFFERENT designs do compare unequal "
                        "(so A is not passing on a blind check)")
        else:
            ok &= check(False, "control needs two designs that fit")

        # C -- a fit does not depend on what this process fitted before it.
        for order in (("cnt4", "cnt5"), ("cnt5", "cnt4")):
            got = fit_in_one_process(order) if set(order) <= set(fresh) else None
            if got is None:
                ok &= check(False, f"{' then '.join(order)}: no in-process fit")
                continue
            for design in order:
                ok &= check(got[design] == fresh[design],
                            f"{' then '.join(order)} in one process: {design} "
                            f"matches its fresh fit ({got[design][:10]} vs "
                            f"{fresh[design][:10]})")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in-one-process"]:
        sys.exit(_in_one_process(sys.argv[2:]))
    sys.exit(main())
