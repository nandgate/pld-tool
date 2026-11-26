#!/usr/bin/env python3
"""Gate: `_publish_gain`'s expander estimate must equal the REALIZED demand drop.

The foldback loop ranks candidates by `_publish_gain`, whose first element is
"cascade expanders this publish would retire". The loop's actual objective is
`_mc_demand`. Those are two separate pieces of arithmetic over the same design,
and this checks that they agree, publish by publish.

The tail of a long publish log is the exhausted end of the search, where no
candidate collapses anything any more and demand stays flat; that is not a
disagreement. Measured over every publish, the estimate is exact on all of
`tests/spichip`, `cnt4`, `cnt5`, `divcnt`, `burcnt` and `sharecnt`. It is cheap,
so it runs on small designs.

The gate asserts a nonzero publish count as well. `designs/ptce` and `cnten`
pack with **zero** foldback publishes, so a gate pointed at those would pass
vacuously and prove nothing.

Run: ``python3 test/test_publish_gain.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import pack as P                                          # noqa: E402

# (name, words.json, .pins) — small, fast, and each publishes something.
DESIGNS = [
    ("cnt4", ROOT / "designs" / "cnt4" / "cnt4.words.json",
             ROOT / "designs" / "cnt4" / "cnt4.pins"),
    ("cnt5", ROOT / "designs" / "cnt5" / "cnt5.words.json",
             ROOT / "designs" / "cnt5" / "cnt5.pins"),
]

ok = True


def check(cond, msg, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'OK' if cond else 'XX'}] {msg}{('  — ' + detail) if detail else ''}")


def run(words, pins):
    """Pack, recording (predicted gain tuple, realized demand drop) per publish."""
    last_gain, rows = {}, []
    o_groups, o_gain, o_pub = P._or_groups, P._publish_gain, P.publish_foldback

    def w_groups(cells):
        last_gain.clear()                      # a new round of candidates
        return o_groups(cells)

    def w_gain(L, groups, cells, caps, target=None):
        t = o_gain(L, groups, cells, caps, target)
        last_gain[frozenset(L)] = t
        return t

    def w_pub(design, name, L):
        before = P._mc_demand(design)
        pred = last_gain.get(frozenset(L))
        r = o_pub(design, name, L)
        rows.append((pred, before - P._mc_demand(design)))
        return r

    P._or_groups, P._publish_gain, P.publish_foldback = w_groups, w_gain, w_pub
    try:
        P.pack(str(words), str(pins))
    finally:
        P._or_groups, P._publish_gain, P.publish_foldback = o_groups, o_gain, o_pub
    return rows


def main():
    total = 0
    for name, words, pins in DESIGNS:
        if not (words.exists() and pins.exists()):
            check(False, f"{name}: packer input present",
                  f"missing {words if not words.exists() else pins}")
            continue
        rows = run(words, pins)
        total += len(rows)
        # A gate that never sees a publish proves nothing.
        check(len(rows) > 0, f"{name}: the foldback pass actually published",
              f"{len(rows)} publishes")
        bad = [(p, d) for p, d in rows if p is None or p[0] != d]
        check(not bad,
              f"{name}: predicted expander retirement == realized demand drop",
              f"{len(rows) - len(bad)}/{len(rows)}"
              + (f", mismatches {bad[:3]}" if bad else ""))

    check(total > 0, "at least one publish was checked overall", f"{total}")
    print("\n" + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
