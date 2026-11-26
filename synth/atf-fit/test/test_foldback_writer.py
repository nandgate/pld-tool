#!/usr/bin/env python3
"""Gate: the assembler WRITES a foldback publisher and RESOLVES a reader.

Two anchors:

  * **fabric-exact** — `router.feedback_column` returns the FLB column index
    (13 for MC14, 15 for MC16/MC32), and `pt1_mux=flb` is the database's own
    value, so the fuses we touch are at the right positions;
  * **round-trip** — after assembling a dual-purpose publisher (a driven output
    whose PT1 publishes a wide AND) plus two in-block readers,
    `verify.decode_cover` shows the publisher's own sum EXCLUDES its PT1, each
    reader's cover CONTAINS the single foldback literal, and
    `verify.foldback_terms` recovers the published AND.

Run: ``python3 test/test_foldback_writer.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import assemble                                            # noqa: E402
import router                                              # noqa: E402
import verify                                              # noqa: E402
from model import Device, extract_field                    # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def pads_into(dev, block, n):
    """`n` distinct package-pad sources that block `block`'s UIM switches can
    select — so a synthetic input set is guaranteed routable into the block."""
    seen = []
    for sw in dev._d["blocks"][block]["switches"]:
        for src in dev._d["switches"][sw]["mux"]["values"]:
            if src.endswith("_PAD") and src not in seen:
                seen.append(src)
    return seen[:n]


def mc_field(dev, fuses, mc, key):
    fld = dev._d["macrocells"][mc][key]
    return dev.value_name(fld, extract_field(fuses, fld))


def pt_cols(dev, fuses, mc, pt):
    a, b = dev._d["macrocells"][mc]["pterm_ranges"][pt]
    return sorted(i for i in range(b - a) if fuses[a + i] == 0)


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. fabric anchor: our FLB column derivation")
    ok &= check(router.feedback_column(dev, "A", "MC14") == 13,
                "feedback_column(A, MC14) == 13 (the MC14_FLB column)")
    ok &= check(router.feedback_column(dev, "A", "MC16") == 15
                and router.feedback_column(dev, "B", "MC32") == 15,
                "feedback_column(A,MC16)==15 and (B,MC32)==15")
    ok &= check(dev._d["macrocells"]["MC14"]["pt1_mux"]["values"]["flb"] == 1,
                "pt1_mux=flb is the DB's own value")

    # --- a dual-purpose publisher on MC14 (block A) + two in-block readers ---
    a, b, c, d, e = pads_into(dev, "A", 5)
    print(f"\n   (synthetic inputs → pads {a} {b} {c} {d} {e})")
    placement = {
        "inputs": {"a": a, "b": b, "c": c, "d": d, "e": e},
        "outputs": {
            # MC14 is an ordinary walk output (data = PT2 = one literal, `e`),
            # and ALSO the publisher: its PT1 carries the wide AND a&b&c.
            "pub": {"mc": "MC14", "pterms": {"PT2": [("e", "P")]}},
            "y1": {"mc": "MC2", "pterms": {"PT1": [("F", "P"), ("d", "P")]}},
            "y2": {"mc": "MC6", "pterms": {"PT2": [("F", "P")]}},
        },
        "foldbacks": {
            "F": {"mc": "MC14", "pterm": [("a", "P"), ("b", "P"), ("c", "P")]},
        },
    }
    fuses = assemble.assemble_logic(dev, placement)

    print("\nB. the publisher is written: pt1_mux=flb + PT1 = the wide AND")
    ok &= check(mc_field(dev, fuses, "MC14", "pt1_mux") == "flb",
                "MC14.pt1_mux == flb")
    # Expected PT1 columns: a,b,c routed as ordinary UIM sources of block A.
    routes = router.route(dev, "A", {a, b, c, d})
    exp_pt1 = sorted(router.column(dev, "A", routes[s], "P") for s in (a, b, c))
    ok &= check(pt_cols(dev, fuses, "MC14", "PT1") == exp_pt1,
                f"MC14.PT1 crosspoints == the routed a,b,c columns {exp_pt1}")

    print("\nC. reader references it by the block-local FLB column, not a UIM")
    flb = router.feedback_column(dev, "A", "MC14")
    ok &= check(flb in pt_cols(dev, fuses, "MC2", "PT1"),
                f"MC2.PT1 contains MC14_FLB column {flb}")
    ok &= check(flb in pt_cols(dev, fuses, "MC6", "PT2"),
                f"MC6.PT2 contains MC14_FLB column {flb}")

    print("\nD. round-trip decode: the shared-expander semantics come back out")
    cover = verify.decode_cover(dev, fuses)
    # publisher's OWN sum excludes PT1 (it left the sum for the foldback).
    pub_lits = [lit for term in cover["MC14"] for lit in term]
    ok &= check(cover["MC14"] == [[(e, "P")]],
                f"MC14 own sum is just its PT2 data (e), NOT a&b&c (got {cover['MC14']})")
    ok &= check(all(s != a for s, _ in pub_lits),
                "the wide AND is absent from the publisher's own cover")
    # readers see the foldback as ONE literal (MC14_FLB — a source distinct from
    # the publisher's own feedback MC14_FLB), plus their own literals. Its VALUE is
    # the complement of the published cube; see verify.foldback_terms.
    ok &= check((("MC14_FLB", "P") in cover["MC2"][0]) and ((d, "P") in cover["MC2"][0]),
                f"MC2 reads (MC14_FLB,P) & (d,P) as one term (got {cover['MC2']})")
    ok &= check(cover["MC6"] == [[("MC14_FLB", "P")]],
                f"MC6 reads just (MC14_FLB,P) (got {cover['MC6']})")
    # and the published AND is recoverable.
    pubs = verify.foldback_terms(dev, fuses)
    ok &= check(pubs.get("MC14_FLB") == sorted([(a, "P"), (b, "P"), (c, "P")]),
                f"foldback_terms recovers MC14_FLB = a&b&c (got {pubs.get('MC14_FLB')})")

    print("\nE. the block-local rule is enforced (a cross-block read is UNSAT)")
    bad = {
        "inputs": {"a": a, "b": b, "c": c},
        "outputs": {"pub": {"mc": "MC14", "pterms": {"PT2": [("a", "P")]}},
                    # MC33 is in block C — it cannot read block A's foldback.
                    "z": {"mc": "MC33", "pterms": {"PT1": [("F", "P")]}}},
        "foldbacks": {"F": {"mc": "MC14", "pterm": [("b", "P"), ("c", "P")]}},
    }
    try:
        assemble.assemble_logic(dev, bad)
        ok &= check(False, "cross-block foldback read should raise RouteError")
    except router.RouteError as exc:
        ok &= check("block-local" in str(exc),
                    f"cross-block read raises RouteError ({exc})")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
