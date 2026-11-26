"""Global output-enable nets — the six GOEs, and who may drive them.

A macrocell's ``oe_mux`` takes exactly ``GND``, ``GOE1``..
``GOE6`` or ``VCC_pt5``: there is **no path from a local macrocell feedback to a
pad's own output enable**. So an enable that is not a single AND term has exactly
one home on this device — a macrocell computes it and one of the six global nets
carries it to the pads.

EVERY FACT HERE IS READ FROM THE DEVICE DATABASE, never restated. The source
sets differ per net and are irregular (GOE3 has three pads, GOE6 has five), which
is exactly the sort of table that rots when it is typed out a second time.

A GOE can be sourced from a pad (``E1_PAD``) or from a macrocell feedback
(``MC11_FB``, that macrocell computing the enable) — ``tests/goefb`` runs both on
the part. A computed enable costs no product term: ``oe_mux=GOEn`` leaves PT5
free, where a PT5 enable takes one term off that cell's own sum
(``solver._own_capacity``).

The enable cell may be buried (``tests/goewide``), and one design may use two
computed enables on two nets (``tests/goetwo``). Every one of the 23 macrocells a
GOE can read has a bonded pad, so a GOE's cell is always behind a pin: spare (its
driver forced off), or an input. See :func:`fb_macrocells`.
"""

NETS = ("GOE1", "GOE2", "GOE3", "GOE4", "GOE5", "GOE6")

# The mux value that parks a net on ground. Two spellings exist per net (the mux
# is 9 fuses and both all-ones and one-off decode to GND); a net nothing drives
# keeps whatever the erased template has, so this is only used to *exclude* the
# GND entries when listing real sources.
_GND_PREFIX = "GND"


def _values(dev, net):
    return dev._d["globals"][net]["mux"]["values"]


def sources(dev, net):
    """``(pads, fbs)`` for one net: pad names (``E1_PAD``) and macrocells
    (``MC11``) it may be driven from, both read from the database."""
    pads, fbs = set(), set()
    for name in _values(dev, net):
        if name.startswith(_GND_PREFIX):
            continue
        if name.endswith("_PAD"):
            pads.add(name)
        elif name.endswith("_FB"):
            fbs.add(name[:-3])
    return pads, fbs


def pad_nets(dev, pad):
    """Nets a given pad (``E1_PAD``) can drive, in net order."""
    return [n for n in NETS if pad in sources(dev, n)[0]]


def fb_nets(dev, mc):
    """Nets a given macrocell's feedback can drive, in net order."""
    return [n for n in NETS if mc in sources(dev, n)[1]]


def fb_macrocells(dev, nets=NETS):
    """Every macrocell whose feedback can drive one of ``nets``.

    This is the placement domain for a cell that has to carry a computed output
    enable — 23 of the 64 macrocells on an ATF1504AS, spread over all four
    blocks, so it constrains placement without forcing a block.
    """
    out = set()
    for n in nets:
        out |= sources(dev, n)[1]
    return out


def source_name(dev, sig, place, in_pad):
    """The mux value naming where ``sig``'s value comes from, or None.

    An input pin drives its pad directly; anything the placer positioned drives
    its macrocell feedback. Returns the string the ``globals.<net>.mux`` field
    expects.
    """
    if sig in in_pad:
        return in_pad[sig] + "_PAD"
    mc = place.get(sig)
    return None if mc is None else mc + "_FB"


def candidates(dev, sig, place, in_pad):
    """Nets that could carry ``sig``, given where it ended up."""
    src = source_name(dev, sig, place, in_pad)
    if src is None:
        return []
    if src.endswith("_PAD"):
        return pad_nets(dev, src)
    return fb_nets(dev, src[:-3])


def assign(dev, enables, place, in_pad):
    """Match enable signals to distinct GOE nets -> ``{sig: (net, source)}``.

    Returns ``None`` if no complete matching exists.

    THE BACKTRACKING IS UNREACHABLE ON THIS DEVICE, and saying so is more
    useful than pretending otherwise. Two mutations established it:

    * Reversing the sort survives the gate — the retry simply undoes it. So the
      sort is a speed heuristic (hardest first, fail near the root), not what
      makes this correct.
    * Removing the retry ALSO survives, and that is a fact about the ATF1504AS,
      not a weak gate. The feedback sets are pairwise disjoint, and the pads
      overlap only as two independent pairs ({GOE2,GOE3} share M11/M30,
      {GOE4,GOE5} share M25/M41). Every component of the conflict graph is that
      small, and greedy-with-skip is exact on it: any instance where greedy fails
      has no matching at all. `test_goe.py` section B asserts the disjointness
      the argument rests on, so if a future part breaks it the claim breaks
      loudly rather than silently.

    The retry stays because it costs nothing and the exactness argument above is
    a property of one device's mux table, which is exactly the sort of thing this
    module exists to stop anyone assuming.
    """
    enables = list(enables)
    if not enables:
        return {}
    cands = {e: candidates(dev, e, place, in_pad) for e in enables}
    if any(not c for c in cands.values()):
        return None
    # Fewest options first: fail fast, and the hard signals claim their nets.
    order = sorted(enables, key=lambda e: len(cands[e]))
    out = {}

    def rec(i, used):
        if i == len(order):
            return True
        e = order[i]
        for net in cands[e]:
            if net in used:
                continue
            out[e] = (net, source_name(dev, e, place, in_pad))
            if rec(i + 1, used | {net}):
                return True
            del out[e]
        return False

    return out if rec(0, set()) else None


def why_unassignable(dev, enables, place, in_pad):
    """A message naming what blocked :func:`assign`, for a refusal a human reads."""
    parts = []
    for e in enables:
        src = source_name(dev, e, place, in_pad)
        cs = candidates(dev, e, place, in_pad)
        parts.append(f"{e} (from {src or 'unplaced'}) -> "
                     + (", ".join(cs) if cs else "NO net can take it"))
    return "; ".join(parts)
