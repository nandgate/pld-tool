#!/usr/bin/env python3
"""Gate: a routing failure cuts its whole Hall set, not one placement.

When a block does not route, the placer adds a no-good and asks z3 again. A
no-good naming only the exact placement that failed is one point of an enormous
space (`tests/pubhost` needs over 11 000 of them). `router.hall_set` returns the
sources that cannot route whatever else is in the block (more of them than the
switches able to carry any of them), and the solver cuts every placement that
brings them all into it (`pubhost`: about 20 refutations).

A cut can never make a bitstream wrong -- the final placement is still routed
by the same matching -- so the risk is a cut that is too BIG: one that excludes
a placement that would have routed, turning a design that fits into a refusal.
That is what A is for.

* **A** -- `hall_set`, on the real device database, over random source sets in
  every block: it says "fails" exactly when `route` fails; the set it returns
  is a genuine Hall violation (fewer candidate switches than sources); and it
  still fails with any other sources added. Both outcomes must occur.
  Mutation, built in: a `hall_set` that returns only the stranded source must
  be caught by the same check.
* **B** -- the solver, on `tests/sharecnt`: with Hall cuts it fits in far
  fewer rounds than with point cuts (`ATF_FIT_POINT_CUTS`), and both fit.
  Needs `tests/sharecnt/build/sharecnt.words.json` (`make` there); a missing
  netlist FAILS the gate rather than skipping it.

Run: ``python3 test/test_hall_cuts.py`` (container: needs z3).
"""

import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "atf15xx"))

import router                                              # noqa: E402
import solver                                              # noqa: E402
from model import Device                                   # noqa: E402
from pack import pack                                      # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def is_hall_violation(dev, block, hall):
    """Fewer switches can carry any of ``hall`` than there are sources in it."""
    reach = set()
    for src in hall:
        reach |= set(router.candidates(dev, block, src))
    return len(reach) < len(hall)


def routes(dev, block, sources):
    try:
        router.route(dev, block, sources)
        return True
    except router.RouteError:
        return False


def part_a(dev):
    print("A. hall_set is a real Hall violation, and fails exactly when route does")
    rng = random.Random(28)
    blocks = sorted(dev._d["blocks"])
    ok = True
    counts = {"routes": 0, "fails": 0}
    mutant_caught = mutant_tried = 0
    for trial in range(400):
        b = rng.choice(blocks)
        pool = sorted({v for sw in dev._d["blocks"][b]["switches"]
                       for v in dev._d["switches"][sw]["mux"]["values"]
                       if v.endswith(("_PAD", "_FB"))})
        srcs = set(rng.sample(pool, rng.randint(30, 48)))
        hall = router.hall_set(dev, b, srcs)
        r = routes(dev, b, srcs)
        if (hall is None) != r:
            return check(False, f"trial {trial}: hall_set and route disagree")
        if hall is None:
            counts["routes"] += 1
            continue
        counts["fails"] += 1
        if not (hall <= srcs and is_hall_violation(dev, b, hall)
                and not routes(dev, b, hall)
                and not routes(dev, b, hall | set(rng.sample(pool, 5)))):
            return check(False, f"trial {trial}: block {b} set of {len(hall)} is "
                                f"not a Hall violation")
        # the mutation: only the stranded source, which alone routes fine
        mutant_tried += 1
        stranded = next(iter(sorted(hall)))
        mutant_caught += not is_hall_violation(dev, b, {stranded})
    ok &= check(bool(counts["routes"] and counts["fails"]),
                f"both outcomes occur: {counts['fails']} failing sets, each a "
                f"Hall violation that still fails with sources added; "
                f"{counts['routes']} routing")
    ok &= check(bool(mutant_tried) and mutant_caught == mutant_tried,
                f"mutation (one source, not the set) caught {mutant_caught} "
                f"of {mutant_tried}")
    return ok


def part_b():
    print("\nB. the solver: Hall cuts refute far fewer placements than point cuts")
    net = REPO / "tests" / "sharecnt" / "build" / "sharecnt.words.json"
    if not net.exists():
        return check(False, f"{net} is missing -- run `make atf-fit` in tests/sharecnt/")
    design = pack(str(net), str(REPO / "tests" / "sharecnt" / "sharecnt.pins"))
    dev = Device("ATF1504AS", package="TQFP44")
    real = router.hall_set
    rounds = {}
    for mode, point in (("hall", False), ("point", True)):
        failures = [0]

        def counting(d, b, srcs):
            got = real(d, b, srcs)
            failures[0] += got is not None
            return got
        router.hall_set = counting
        solver._POINT_CUTS = point
        try:
            solver.place_and_route(dev, design)
            rounds[mode] = failures[0]
        except solver.PlaceRouteUnsat as e:
            rounds[mode] = None
            print(f"      {mode}: {e}")
        finally:
            router.hall_set = real
            solver._POINT_CUTS = False
    ok = check(rounds["hall"] is not None and rounds["point"] is not None,
               f"sharecnt fits both ways ({rounds})")
    if ok:
        ok &= check(rounds["point"] >= 3 * max(rounds["hall"], 1),
                    f"Hall cuts: {rounds['hall']} refutations, point cuts: "
                    f"{rounds['point']}")
    return ok


def main():
    print(__doc__.splitlines()[0])
    ok = part_a(Device("ATF1504AS", package="TQFP44"))
    ok &= part_b()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
