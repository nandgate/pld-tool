#!/usr/bin/env python3
"""Gate: ``ATF_FIT_FB_TRIES`` -- best of N publisher picks.

`pack._extract_dual_foldbacks` runs the publisher loop N times and keeps the
lowest macrocell demand. Checked on every extraction call while packing
`designs/divcnt`, a design whose tries really do differ:

  A. try 0 is the greedy (no generator), and try t > 0 draws from a FRESH
     ``random.Random(t)`` -- so the result depends neither on call order nor on
     what was packed before;
  B. the design kept is the lowest demand of the N, the EARLIEST try on a tie,
     and never worse than the greedy;
  C. packing is deterministic: divcnt twice, and divcnt after another design,
     give the same design;
  D. N = 1 is the greedy and nothing else -- one try, no generator.

What it does NOT show: that best-of-N ever beats the greedy. On divcnt it never
does (try 0 is always the minimum); `tests/spichip` is where it does (see its
Makefile), which is too slow to pack here.

Host, stdlib only:   python3 test/test_fb_tries.py
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pack as P                                          # noqa: E402

DIVCNT = (ROOT / "designs" / "divcnt" / "divcnt.words.json",
          ROOT / "designs" / "divcnt" / "divcnt.pins")
OTHER = (ROOT / "designs" / "cnt5" / "cnt5.words.json",
         ROOT / "designs" / "cnt5" / "cnt5.pins")
TRIES = 8

ok = True


def check(cond, msg, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'OK' if cond else 'XX'}] {msg}{('  — ' + detail) if detail else ''}")


def snap(design):
    """A canonical text form of what an extraction call decides."""
    keep = {k: design.get(k) for k in ("outputs", "nodes", "foldbacks")}
    return json.dumps(keep, sort_keys=True, default=lambda o: (
        sorted(map(repr, o)) if isinstance(o, (set, frozenset)) else repr(o)))


def packed(words, pins):
    return snap(P.pack(str(words), str(pins)))


def record(tries, words, pins):
    """Pack with ``tries``; return one entry per extraction call:
    (per-try [(generator state at entry or None, demand, snapshot)],
     returned demand, snapshot of the design kept)."""
    calls, cur = [], []
    o_once, o_ext = P._extract_dual_foldbacks_once, P._extract_dual_foldbacks

    def w_once(design, maxp, rng):
        state = None if rng is None else rng.getstate()
        d = o_once(design, maxp, rng)
        cur.append((state, d, snap(design)))
        return d

    def w_ext(design, maxp=32):
        cur.clear()
        d = o_ext(design, maxp)
        calls.append((list(cur), d, snap(design)))
        return d

    P._FB_TRIES = tries
    P._extract_dual_foldbacks_once, P._extract_dual_foldbacks = w_once, w_ext
    try:
        P.pack(str(words), str(pins))
    finally:
        P._extract_dual_foldbacks_once, P._extract_dual_foldbacks = o_once, o_ext
    return calls


def main():
    print(f"ATF_FIT_FB_TRIES={TRIES} on designs/divcnt")
    calls = record(TRIES, *DIVCNT)
    differ = [c for c in calls if len({d for _s, d, _x in c[0]}) > 1]
    check(calls, f"{len(calls)} extraction calls recorded")
    check(differ, f"{len(differ)} of them have tries that differ in demand",
          "if none did, the choice below would be untested")

    # A
    check(all(len(t) == TRIES for t, _d, _x in calls), f"every call runs {TRIES} tries")
    check(all(t[0][0] is None for t, _d, _x in calls), "try 0 is the greedy (no generator)")
    fresh = all(t[k][0] == random.Random(k).getstate()
                for t, _d, _x in calls for k in range(1, len(t)))
    check(fresh, "try t > 0 starts from a fresh random.Random(t)")

    # B
    lowest = earliest = never_worse = True
    for tries, demand, kept in calls:
        best = min(d for _s, d, _x in tries)
        first = next(x for _s, d, x in tries if d == best)
        lowest &= demand == best
        earliest &= kept == first
        never_worse &= demand <= tries[0][1]
    check(lowest, "the demand returned is the lowest of the tries")
    check(earliest, "the design kept is the earliest try with that demand")
    check(never_worse, "never worse than the greedy try")

    # C
    alone = packed(*DIVCNT)
    again = packed(*DIVCNT)
    packed(*OTHER)
    after = packed(*DIVCNT)
    check(alone == again, "divcnt packs to the same design twice")
    check(alone == after, "and the same after packing cnt5 in between")

    # D
    one = record(1, *DIVCNT)
    check(all(len(t) == 1 and t[0][0] is None for t, _d, _x in one),
          "N = 1: one try per call, the greedy")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
