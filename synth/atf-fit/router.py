"""The router — assign array input signals to UIM switches, derive PT columns.

Each logic block presents its product terms with 96 input columns:

  * columns 0-15  : the 16 in-block macrocell feedbacks ``MC<n>_FLB`` (true only);
  * columns 16-95 : the block's 40 UIM switches, each in true (``_P``) and
    complement (``_N``) form.

A UIM switch is a 10:1 mux that selects **one** source — a package pad
(``M<n>_PAD``) or a macrocell feedback (``MC<n>_FB``) — onto its column pair.
Routing a set of source signals into a block is therefore a **bipartite
matching**: sources ↔ the switches able to carry them, each switch used once.
This module does that matching (deterministically, lowest switch index first)
and turns a matched
``(switch, polarity)`` into a concrete crosspoint column via ``pterm_points``.

The matching is what lets the router report a *provable* failure: if some source
cannot be assigned a free switch, the design does not route into that block, and
we say which source is starved.
"""
import os

__all__ = ["candidates", "route", "hall_set", "column", "RouteError"]


class RouteError(Exception):
    """No complete assignment of sources to UIM switches exists."""


def _block_switches(dev, block):
    return dev._d["blocks"][block]["switches"]


# ATF_FIT_SWITCH_ROT rotates a source's UIM-switch candidate list, so the router
# picks a DIFFERENT legal switch for the same design and placement.
# INSTRUMENTATION ONLY, off by default and never set by the flow.
#
#   ATF_FIT_SWITCH_ROT=1              rotate every source's candidates by 1
#   ATF_FIT_SWITCH_ROT=MC9_FB:2       rotate only that source's, by 2
#
# INSTRUMENTATION ONLY. Rotating is the only way to vary the switch the router
# chooses with everything else held fixed.
_ROT = os.environ.get("ATF_FIT_SWITCH_ROT", "").strip()
_ROT_SRC, _, _ROT_N = _ROT.rpartition(":")
_ROT_N = int(_ROT_N) if _ROT_N else 0


def candidates(dev, block, source):
    """UIM switches in ``block`` that can select ``source`` (lowest index first)."""
    d = dev._d
    c = [sw for sw in _block_switches(dev, block)
         if source in d["switches"][sw]["mux"]["values"]]
    if _ROT_N and c and (not _ROT_SRC or _ROT_SRC == source):
        k = _ROT_N % len(c)
        c = c[k:] + c[:k]
    return c


def route(dev, block, sources):
    """Assign each source in ``sources`` to a distinct UIM switch in ``block``.

    Returns ``{source: switch}``. Deterministic: sources are processed in sorted
    order and each grabs the lowest-index feasible switch, re-augmenting when a
    switch is contended (Kuhn's algorithm). Raises :class:`RouteError` naming the
    first source that cannot be matched.
    """
    sources = sorted(set(sources))
    match = {}  # switch -> source

    def augment(src, seen):
        for sw in candidates(dev, block, src):
            if sw in seen:
                continue
            seen.add(sw)
            if sw not in match or augment(match[sw], seen):
                match[sw] = src
                return True
        return False

    for src in sources:
        if not augment(src, set()):
            raise RouteError(
                f"cannot route {src} into block {block}: no free UIM switch "
                f"(candidates {candidates(dev, block, src)} all taken)")

    return {src: sw for sw, src in match.items()}


def hall_set(dev, block, sources):
    """``None`` if ``sources`` route into ``block``; otherwise a set of sources
    that cannot, whatever else is routed there -- a Hall violation: more sources
    than the switches able to carry any of them.

    The same matching as :func:`route`. When the augmenting search from one
    source fails, every switch it reached is taken, and each source it reached
    had all of its candidates searched, so those sources plus the stranded one
    outnumber the switches between them by one. Adding sources never repairs
    that, which is what lets the placer cut every placement that brings this
    set into the block rather than only the one placement that failed.
    """
    sources = sorted(set(sources))
    match = {}

    def augment(src, seen):
        for sw in candidates(dev, block, src):
            if sw in seen:
                continue
            seen.add(sw)
            if sw not in match or augment(match[sw], seen):
                match[sw] = src
                return True
        return False

    for src in sources:
        seen = set()
        if not augment(src, seen):
            return {src} | {match[sw] for sw in seen}
    return None


def column(dev, block, switch, polarity):
    """Crosspoint column for a matched switch in true (``P``) / comp (``N``) form."""
    if polarity not in ("P", "N"):
        raise ValueError(f"polarity must be 'P' or 'N', not {polarity!r}")
    return dev._d["blocks"][block]["pterm_points"][f"{switch}_{polarity}"]


def feedback_column(dev, block, mc):
    """Column for an in-block macrocell foldback feedback ``MC<n>_FLB``."""
    return dev._d["blocks"][block]["pterm_points"][f"{mc}_FLB"]
