#!/usr/bin/env python3
"""Gate: a foldback whose own cube reads another foldback is COUPLED into its block.

A foldback column is published on a macrocell's PT1 and read as one literal off
the block-local ``MC<n>_FLB`` column. A reader of a column therefore costs no UIM
switch — and a publisher's own PT1 is just another product term, so the same is
true when one column's cube references another. Two halves make that safe:

  1. `fb_sources` skips foldback literals (without it, a nesting column reaches
     `concrete_source` and fails with "literal fb$0 is neither input, output,
     nor node"), and
  2. `readers_of` counts a nesting publisher as a READER of the inner column.

The packer does not *take* nesting by default — see A. The result is defence in
depth: the packer does not create nesting, and if anything ever does, the solver
places it safely instead of emitting a wrong bitstream.

**Part 2 is the whole safety argument, and part 1 alone is worse than the crash.**
The FLB column is block-local. Skip the literal without the coupling and the
inner column can be placed in a block the outer publisher cannot see — a fit that
succeeds and emits a bitstream that is WRONG on silicon, while a readback
`verify` passes clean, because verify compares fuses to the design and both agree
about a column that physically does not reach its consumer. The crash was the
safe failure; the coupling is what replaces it.

What is checked:

* **A** — the packer REFUSES to publish a nesting OR by default. Not because
  the flow cannot handle one (B shows it can) but because taking them is
  ruinous for place-and-route: on `tests/sharecnt` a five-minute fit becomes a
  timeout. `ATF_FIT_NEST=1` lifts the refusal for experiments.
* **B** — for every published column, every OTHER column whose cube reads it is
  registered as one of its readers. That is the exact relation `place_and_route`
  turns into "share a block", so this is the property the coupling rests on.
* **C** — a control on the CHECKER: a design built WITH nesting must be seen as
  nesting. Without it, B can pass on a detector that recognises nothing.

Run: ``python3 test/test_foldback_nesting.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import pack                                                # noqa: E402
import solver                                              # noqa: E402
from model import Device                                   # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def nesting(design):
    """``{publisher: {columns its own cube reads}}`` — the relation the solver
    must couple into one block. Reads the emitted design only, so it would catch
    a nesting column however it arose."""
    fbs = design.get("foldbacks", {})
    out = {}
    for name, spec in fbs.items():
        refs = {sig for sig, _pol in spec["term"] if sig in fbs and sig != name}
        if refs:
            out[name] = refs
    return out


def nesting_candidate_design():
    """A design whose only publishable OR contains an existing foldback literal.

    `y` spells out ``a·fb$seed + a·x`` — two terms sharing the base ``a`` and
    differing only in ``fb$seed`` vs ``x``, the shape `pack._or_groups` reports
    as an OR waiting to be published. Publishing it puts ``(fb$seed, 'N')`` into
    the new column's own cube.

    The seed is ``fb$seed``, NOT ``fb$0``: `_extract_dual_foldbacks` names its
    columns ``fb$<round>`` from 0 regardless of what the design already carries,
    so a seed called ``fb$0`` is silently OVERWRITTEN and the design ends up with
    a column referencing itself. That cost a debugging round here.

    Pins are real TQFP44 I/O pads (2, 3, 5, 6, 8 — from the breakout map), not
    2/3/4/5: pin 4 is not an I/O pin and `place_and_route`
    rejects it, so B could never run.
    """
    pins = {n: {"pin": p} for n, p in
            [("a", 2), ("x", 3), ("p", 5), ("q", 6)]}
    return {
        "inputs": pins,
        "outputs": {
            "y": {"cover": [[("a", "P"), ("fb$seed", "P")],
                            [("a", "P"), ("x", "P")]],
                  "invert": False, "toggle": False, "registered": None,
                  "oe": None, "pin": 8},
        },
        "nodes": {},
        "foldbacks": {"fb$seed": {"term": [("p", "N"), ("q", "N")]}},
    }


def _block_of(mc):
    return (int(mc[2:]) - 1) // 16


def selected_ors(design):
    """Every literal set `_extract_dual_foldbacks` chooses to publish.

    Recorded from `publish_foldback` calls rather than read off the emitted
    design: the pass rewinds to its cheapest snapshot, so a publish whose freed
    cascade expander exactly pays for the new column nets to zero and is undone.
    A gate reading only the final design cannot see the choice at all.
    """
    calls = []
    original = pack.publish_foldback

    def spy(design_, name, literals):
        calls.append(frozenset(literals))
        return original(design_, name, literals)

    pack.publish_foldback = spy
    try:
        pack._extract_dual_foldbacks(design)
    finally:
        pack.publish_foldback = original
    return calls


def main():
    print(__doc__.splitlines()[0])
    ok = True

    # -- A: the capability exists at all ------------------------------------
    d = nesting_candidate_design()
    before = set(d["foldbacks"])
    chosen = selected_ors(d)
    nested_choices = [L for L in chosen if any(s in before for s, _p in L)]
    ok &= check(not nested_choices,
                f"packer REFUSES a nesting OR by default "
                f"(selected {len(chosen)}, nesting {len(nested_choices)})")

    # -- B: the SOLVER actually couples them into one block -----------------
    # This runs place_and_route rather than recomputing the pairing here. An
    # earlier draft of this gate mirrored `readers_of`'s construction in the
    # test, which proves nothing: deleting the solver's coupling would have left
    # it passing. Ask the placer where the two columns landed instead.
    bad = nesting_candidate_design()
    pack.publish_foldback(bad, "fb$new", [("fb$seed", "P"), ("x", "P")])
    ok &= check(nesting(bad) == {"fb$new": {"fb$seed"}},
                "the probe design really does nest (otherwise B proves nothing)")
    try:
        placement = solver.place_and_route(Device("ATF1504AS"), bad)
    except Exception as exc:                                 # noqa: BLE001
        ok &= check(False, f"place_and_route on a nesting design: "
                           f"{type(exc).__name__}: {str(exc)[:90]}")
        placement = None
    if placement is not None:
        mcs = {k: v.get("mc") for k, v in placement.get("foldbacks", {}).items()}
        ok &= check(all(mcs.get(n) for n in ("fb$seed", "fb$new")),
                    f"both columns were placed ({mcs})")
        if all(mcs.get(n) for n in ("fb$seed", "fb$new")):
            b_in, b_out = _block_of(mcs["fb$seed"]), _block_of(mcs["fb$new"])
            ok &= check(b_in == b_out,
                        f"publisher and the column it reads share a block "
                        f"(fb$new={mcs['fb$new']} blk{b_out}, "
                        f"fb$seed={mcs['fb$seed']} blk{b_in})")

    # -- C: the detector is not blind ---------------------------------------
    clean = nesting_candidate_design()
    ok &= check(not nesting(clean),
                "control: a design with no nesting reports none")
    ok &= check(nesting(bad) == {"fb$new": {"fb$seed"}},
                f"control: nesting IS detected when present "
                f"(got {nesting(bad) or 'nothing'})")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
