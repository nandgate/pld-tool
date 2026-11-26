"""Structural verification — decode a bitstream back to its logic cover.

This is how the fitter checks itself: read the fuses
we assembled, walk every driven macrocell's product terms, resolve each connected
crosspoint column back through `pterm_points` and the UIM switch settings to the
*source* it carries, and recover a per-macrocell cover of `(source, polarity)`
literals. Comparing that against the intended cover proves the assembled bits
implement the requested logic.

Product-term reading follows prjbureau's convention: a PT whose fuses are all-1
is VCC (constant true), all-0 is GND (unused), otherwise the connected columns
(fuse == 0) are its literals.
"""

from itertools import product

from model import extract_field

# Which product terms actually reach a macrocell's sum.
#
# PT3/PT4/PT5 are shared between the sum and the async-reset / clock-enable /
# output-enable functions (see assemble.PT_SUM_MUX).
#
# PT1 is shared differently: `pt1_mux=flb` publishes it on the block-local foldback
# column `MC<n>_FLB` — readable as a single literal by any product term in the
# block, and NOT part of this macrocell's own sum. The column carries the cube's
# COMPLEMENT, so what a reader gets is an OR of literals for the price of one
# (see `foldback_terms`). That is how a borrow chain factors
# (test/test_foldback_writer.py); reading PT1 as a cover term would report logic the
# macrocell does not compute.
# PT2 is shared a third way: `pt2_mux=xor` takes it OUT of the sum and makes it
# the macrocell XOR's second operand, so the cell computes `sum ⊕ PT2` (see
# `xor_pt_term`). Reading PT2 as a cover term in that configuration reports an OR
# where the silicon computes an XOR. Authority for the routing:
# /opt/prjbureau/docs/options/logic.rst, "PT1/PT2 routing group".
_PT_SUM_MUX = {"PT1": "pt1_mux", "PT2": "pt2_mux",
               "PT3": "pt3_mux", "PT4": "pt4_mux", "PT5": "pt5_mux"}

__all__ = ["resolve_net", "decode_cover", "eval_cover", "truth_table",
           "output_function"]


def resolve_net(dev, block, net, fuses):
    """Map a pterm-column net name to the ``(source, polarity)`` it carries.

    ``UIM<n>_P``/``_N`` → the switch's selected source (pad or feedback) with
    polarity ``P``/``N``.

    ``MC<n>_FLB`` → itself. The foldback column is its own source, kept distinct
    from the publisher's ordinary feedback ``MC<n>_FB``: a macrocell can publish a
    foldback *and* drive its own sum, and those are two different signals. **The
    column carries the COMPLEMENT of the published product term** — see
    :func:`foldback_terms`.
    """
    if net.endswith("_FLB"):
        return (net, "P")
    sw, pol = net.rsplit("_", 1)      # e.g. UIM44_N -> ("UIM44","N")
    mux = dev._d["switches"][sw]["mux"]
    val = extract_field(fuses, mux)
    source = next((k for k, v in mux["values"].items() if v == val), f"?{val}")
    return (source, pol)


def decode_cover(dev, fuses):
    """Return ``{mc: [pterm, ...]}`` for every driven output macrocell.

    Each ``pterm`` is either the string ``"VCC"`` or a sorted list of
    ``(source, polarity)`` literals (an all-GND / unused term is omitted).
    """
    d = dev._d
    cover = {}
    for mc_name, mc in d["macrocells"].items():
        oe = mc.get("oe_mux")
        if not isinstance(oe, dict):
            continue                                    # no macrocell here at all
        if extract_field(fuses, oe) == 0:
            # Driver off — but that does NOT mean "no logic". A buried cell placed
            # on a JTAG pad has `oe_mux=GND` on purpose (the pad is a live JTAG
            # pin), and still feeds the array through `MC<n>_FB`. Skipping those
            # made this decoder blind to them: breakout_test's `index[1]` landed on
            # MC8, the bitstream was correct, and the simulation simply never
            # evaluated the register — the counter "did not toggle".
            #
            # A cascade expander also has its driver off, and that one really is
            # not a standalone output: its sum goes onto the chain (`cas_mux=sum`),
            # and `cascade_cover` walks it. Unused macrocells carry no product
            # terms at all.
            cas = mc.get("cas_mux")
            if cas is not None and dev.value_name(cas, extract_field(fuses, cas)) == "sum":
                continue
            if not any(1 in fuses[a:b] for a, b in mc["pterm_ranges"].values()):
                continue
        block = mc["block"]
        pp = d["blocks"][block]["pterm_points"]
        inv_pp = {v: k for k, v in pp.items()}
        terms = []
        for pt, (a, b) in mc["pterm_ranges"].items():
            # PT3/PT4/PT5 only reach the sum when their mux says so; otherwise the
            # term is spent on the async-reset / clock-enable / output-enable
            # function and must NOT be decoded as part of the cover. Reading the
            # crosspoints without this check would decode a mis-steered PT3 as a
            # cover term the silicon never ORs in.
            sel = _PT_SUM_MUX.get(pt)
            if sel is not None:
                fld = mc.get(sel)
                if fld is not None and dev.value_name(fld, extract_field(fuses, fld)) != "sum":
                    continue
            seg = fuses[a:b]
            if 1 not in seg:
                continue                                # all-0 -> GND (unused)
            if 0 not in seg:
                terms.append("VCC")                     # all-1 -> constant true
                continue
            lits = [resolve_net(dev, block, inv_pp[i], fuses)
                    for i in range(b - a) if fuses[a + i] == 0]
            terms.append(sorted(lits))
        cover[mc_name] = terms
    return cover


def cascade_cover(dev, fuses, mc):
    """A macrocell's **effective** sum: its own terms plus everything arriving on
    the cascade chain from below.

    A cone wider than one macrocell spills onto expanders at MC(n-1), MC(n-2), …,
    each flagged ``cas_mux=sum``; the chain's value is implicitly ORed into the
    next macrocell's sum. Reading only ``decode_cover(mc)`` therefore *understates*
    a cascaded output — it would report the handful of terms that happened to land
    on the consumer and silently miss the five-per-expander below it.

    Walks down while the neighbour is an expander, and stops at the block edge
    (a chain never crosses one). Returns the union of terms, farthest expander
    first — order is irrelevant, the sum is commutative.
    """
    d = dev._d
    n = int(mc[2:])
    block = d["macrocells"][mc]["block"]
    own = decode_cover(dev, fuses).get(mc, [])
    chain = []
    m = n - 1
    while m >= 1:
        prev = f"MC{m}"
        pmc = d["macrocells"].get(prev)
        if pmc is None or pmc["block"] != block:
            break                                       # chains stay in one block
        cas = pmc.get("cas_mux")
        if cas is None or dev.value_name(cas, extract_field(fuses, cas)) != "sum":
            break                                       # not an expander -> chain ends
        chain.insert(0, _raw_cover(dev, fuses, prev))
        m -= 1
    terms = []
    for c in chain:
        terms.extend(c)
    terms.extend(own)
    return terms


def _raw_cover(dev, fuses, mc):
    """Cover of a macrocell ignoring the oe_mux gate — an expander may sit on a
    bonded pad with its driver off (oe_mux=GND), which ``decode_cover`` skips."""
    d = dev._d
    mcd = d["macrocells"][mc]
    block = mcd["block"]
    pp = d["blocks"][block]["pterm_points"]
    inv_pp = {v: k for k, v in pp.items()}
    terms = []
    for pt, (a, b) in mcd["pterm_ranges"].items():
        sel = _PT_SUM_MUX.get(pt)
        if sel is not None:
            fld = mcd.get(sel)
            if fld is not None and dev.value_name(fld, extract_field(fuses, fld)) != "sum":
                continue
        seg = fuses[a:b]
        if 1 not in seg:
            continue
        if 0 not in seg:
            terms.append("VCC")
            continue
        terms.append(sorted(resolve_net(dev, block, inv_pp[i], fuses)
                            for i in range(b - a) if fuses[a + i] == 0))
    return terms


def foldback_terms(dev, fuses):
    """Return ``{MC<n>_FLB: [(source, polarity), ...]}`` for every foldback
    publisher — the AND cube its PT1 carries, resolved to source literals.

    A publisher sets ``pt1_mux=flb``: its PT1 leaves its own sum (``decode_cover``
    skips it) and appears on the block-local ``MC<n>_FLB`` column.

    **The column carries the COMPLEMENT of that cube.** A reader of
    ``MC<n>_FLB`` sees ``~(l1 & l2 & … & lk)`` = ``~l1 | ~l2 | … | ~lk``. That is
    what makes the foldback worth having: it turns an **OR of literals**, which
    costs one product term per literal when written inline, into a single literal.

    `test/test_foldback_writer.py` checks this polarity, and the arithmetic only
    works that way — a divider's borrow term needs "counter ≠ 0", not
    "counter == 0".
    """
    d = dev._d
    pubs = {}
    for mc_name, mc in d["macrocells"].items():
        p1 = mc.get("pt1_mux")
        if p1 is None or dev.value_name(p1, extract_field(fuses, p1)) != "flb":
            continue
        block = mc["block"]
        inv_pp = {v: k for k, v in d["blocks"][block]["pterm_points"].items()}
        a, b = mc["pterm_ranges"]["PT1"]
        lits = [resolve_net(dev, block, inv_pp[i], fuses)
                for i in range(b - a) if fuses[a + i] == 0]
        pubs[f"{mc_name}_FLB"] = sorted(lits)
    return pubs


def foldback_value(term, values):
    """Value a foldback column carries, given its published cube's literal values:
    the cube's **complement**. One place, so a checker cannot quietly disagree
    with the assembler about the sense."""
    v = 1
    for sig, pol in term:
        b = values[sig]
        v &= b if pol == "P" else (1 - b)
    return 1 - v


def _is_registered(dev, fuses, mc):
    """True when this macrocell's output comes from its STORAGE element rather
    than from the sum -- a D flip-flop or a transparent latch.

    `storage` alone cannot answer this. Its erased value decodes as `latch`,
    so every unconfigured macrocell on the device would read as a latch; it is
    the `sync` mux that says the storage element is actually in the path. That
    is why the check is a conjunction and not a lookup."""
    m = dev._d["macrocells"][mc]
    if dev.value_name(m["storage"],
                      extract_field(fuses, m["storage"])) not in ("dff", "latch"):
        return False
    return (dev.value_name(m["o_mux"], extract_field(fuses, m["o_mux"])) == "sync"
            or dev.value_name(m["fb_mux"], extract_field(fuses, m["fb_mux"])) == "sync")


def _is_latch(dev, fuses, mc):
    """True when this macrocell holds a LEVEL-SENSITIVE latch: Q follows D while
    the gate is high and holds when it falls, rather than sampling on an edge.
    One fuse apart from a D flip-flop, and the same `sync` guard applies."""
    m = dev._d["macrocells"][mc]
    return (_is_registered(dev, fuses, mc)
            and dev.value_name(m["storage"],
                               extract_field(fuses, m["storage"])) == "latch")


def _gclk_source(dev, fuses, mc):
    """``(source, invert)`` for the global clock net this macrocell selects --
    e.g. ``("C2_PAD", False)``. The net's `mux` names the pad, so a level read of
    the clock (which a latch gate needs and an edge-triggered register does not)
    resolves through :func:`simulate`'s ordinary ``source_value``."""
    m = dev._d["macrocells"][mc]
    net = dev.value_name(m["gclk_mux"], extract_field(fuses, m["gclk_mux"]))
    g = dev._d["globals"][net]
    src = dev.value_name(g["mux"], extract_field(fuses, g["mux"]))
    inv = dev.value_name(g["invert"], extract_field(fuses, g["invert"])) == "on"
    return src, inv


def _is_toggle(dev, fuses, mc):
    m = dev._d["macrocells"][mc]
    xb = m.get("xor_b_mux")
    return (xb is not None
            and dev.value_name(xb, extract_field(fuses, xb)) == "ff_qn")


def _async_set_term(dev, fuses, mc):
    """The async-set product term (list of ``(source, pol)`` literals) if this
    macrocell async-sets on PT5 (``pt5_func=as`` with ``pt5_mux=as_oe``), else
    None. A ``$_DFF_PP1_`` forces Q to 1 whenever this term is true — the fabric's
    only asynchronous set, since there is no global preset net."""
    m = dev._d["macrocells"][mc]
    pf, pm = m.get("pt5_func"), m.get("pt5_mux")
    if not isinstance(pf, dict) or dev.value_name(pf, extract_field(fuses, pf)) != "as":
        return None
    if not isinstance(pm, dict) or dev.value_name(pm, extract_field(fuses, pm)) != "as_oe":
        return None
    block = m["block"]
    inv_pp = {v: k for k, v in dev._d["blocks"][block]["pterm_points"].items()}
    a, b = m["pterm_ranges"]["PT5"]
    if 1 not in fuses[a:b]:
        return None                                       # empty term: never sets
    return sorted(resolve_net(dev, block, inv_pp[i], fuses)
                  for i in range(b - a) if fuses[a + i] == 0)


def _ptclk_term(dev, fuses, mc):
    """The product-term clock literal(s) if this macrocell clocks off PT4
    (``pt4_func=clk`` with ``pt4_mux=clk_ce``), else None. The register captures D
    only on a RISING edge of this term (posedge), not on a global clock."""
    m = dev._d["macrocells"][mc]
    pf, pm = m.get("pt4_func"), m.get("pt4_mux")
    if not isinstance(pf, dict) or dev.value_name(pf, extract_field(fuses, pf)) != "clk":
        return None
    if not isinstance(pm, dict) or dev.value_name(pm, extract_field(fuses, pm)) != "clk_ce":
        return None
    block = m["block"]
    inv_pp = {v: k for k, v in dev._d["blocks"][block]["pterm_points"].items()}
    a, b = m["pterm_ranges"]["PT4"]
    if 1 not in fuses[a:b]:
        return None
    return sorted(resolve_net(dev, block, inv_pp[i], fuses)
                  for i in range(b - a) if fuses[a + i] == 0)


def _ce_term(dev, fuses, mc):
    """The CLOCK-ENABLE literal(s) if this macrocell gates its register off PT4
    (``pt4_func=ce`` with ``pt4_mux=clk_ce``), else None. The register captures D
    only while this product term is true; otherwise it holds Q.

    ``pt4_func=ce`` ALONE means nothing — it is the erased template's default
    (fuse value 0), and the registered configs write it explicitly. What turns the
    enable on is ``pt4_mux`` leaving ``sum`` for ``clk_ce``, which is why both are
    required here. `INPUT_PAD_CONFIG` and `BURIED_COMB_CONFIG` do park a
    non-registered macrocell at ``clk_ce``; a clock enable on a cell with no
    flip-flop gates nothing, and `simulate` only consults this for registers."""
    m = dev._d["macrocells"][mc]
    pf, pm = m.get("pt4_func"), m.get("pt4_mux")
    if not isinstance(pf, dict) or dev.value_name(pf, extract_field(fuses, pf)) != "ce":
        return None
    if not isinstance(pm, dict) or dev.value_name(pm, extract_field(fuses, pm)) != "clk_ce":
        return None
    block = m["block"]
    inv_pp = {v: k for k, v in dev._d["blocks"][block]["pterm_points"].items()}
    a, b = m["pterm_ranges"]["PT4"]
    if 1 not in fuses[a:b]:
        return None                      # row is all-connected = the constant 0
    return sorted(resolve_net(dev, block, inv_pp[i], fuses)
                  for i in range(b - a) if fuses[a + i] == 0)


def output_enable(dev, fuses, mc):
    """What gates a macrocell's pad driver: ``"GND"`` (never driven), ``"VCC"``
    (always driven) or the PT5 output-enable term as ``(source, pol)`` literals.

    ``oe_mux=VCC_pt5`` selects PT5 when ``pt5_func=oe``; an erased PT5 row (all
    fuses 1) is the constant true, which is how an ordinary output is enabled. A
    global OE net (``GOE1``..``GOE6``) is refused by name rather than guessed:
    nothing here resolves a GOE back to its pin yet, and a wrong guess would
    report a pad as driven when it is not."""
    m = dev._d["macrocells"][mc]
    om = m["oe_mux"]
    sel = dev.value_name(om, extract_field(fuses, om))
    if sel == "GND":
        return "GND"
    if sel != "VCC_pt5":
        raise NotImplementedError(f"{mc}: oe_mux={sel} -- global OE nets are not "
                                  f"decoded by output_enable")
    pf = m["pt5_func"]
    if dev.value_name(pf, extract_field(fuses, pf)) != "oe":
        return "VCC"                     # PT5 is an async set, not an enable
    a, b = m["pterm_ranges"]["PT5"]
    if 0 not in fuses[a:b]:
        return "VCC"                     # erased row: the constant true
    if 1 not in fuses[a:b]:
        return "GND"                     # every column connected: constant false
    block = m["block"]
    inv_pp = {v: k for k, v in dev._d["blocks"][block]["pterm_points"].items()}
    return sorted(resolve_net(dev, block, inv_pp[i], fuses)
                  for i in range(b - a) if fuses[a + i] == 0)


def simulate(dev, fuses, inputs, cycles, watch):
    """Clock the assembled design as a state machine and return the sampled
    ``watch`` macrocells' Q over ``cycles`` steps (list of ``{mc: bit}``); a
    watched combinational cell reports its output instead.

    All flip-flops start at 0 (reset released), ``inputs`` maps a source string
    (``"M<n>_PAD"``) to a constant bit, and each step samples the flops **after**
    the edge. A registered macrocell's D is its decoded sum; a **toggle** macrocell
    (``xor_b_mux=ff_qn``) is ``D = sum ⊕ Q``, the XOR self-toggle.

    This exercises placement/routing/cover end-to-end: a counter must actually
    count. It shares the assembler's *model* of the ff_qn XOR, so it cannot by
    itself prove that model matches silicon — that takes a programmed part (see
    assemble.XOR_SELF_TOGGLE_CONFIG).
    """
    d = dev._d
    pad_owner = {m["pad"]: name for name, m in d["macrocells"].items()
                 if m.get("pad")}
    pubs = foldback_terms(dev, fuses)

    def driven(mc):
        oe = d["macrocells"][mc].get("oe_mux")
        return isinstance(oe, dict) and extract_field(fuses, oe) != 0

    cur = {}                                             # this cycle's input values

    def input_at(src, cyc):
        v = inputs.get(src, 0)
        return v[cyc] if isinstance(v, (list, tuple)) else v

    def source_value(src, state, cache):
        if src.endswith("_PAD"):
            pad = src[:-4]
            owner = pad_owner.get(pad)
            if owner is not None and driven(owner):
                return mc_value(owner, state, cache)
            return cur.get(src, 0)                        # external input pad
        if src.endswith("_FLB"):                         # a foldback column
            return foldback_value(
                pubs[src], {s: source_value(s, state, cache) for s, _ in pubs[src]})
        if src.endswith("_FB"):
            return mc_value(src[:-3], state, cache)       # "MC<n>" own feedback
        raise ValueError(f"unrecognized source {src!r}")

    def mc_value(mc, state, cache):
        if _is_registered(dev, fuses, mc):
            return state[mc]                             # Q, sampled from state
        if mc in cache:                                 # combinational: eval once
            return cache[mc]
        cache[mc] = 0                                    # guard combinational loops
        terms = cascade_cover(dev, fuses, mc)
        invert, xor_term = _xor_config(dev, fuses, mc)
        vals = {s: source_value(s, state, cache)
                for t in list(terms) + ([xor_term] if xor_term else [])
                if t != "VCC" for s, _ in t}
        cache[mc] = eval_cover(terms, invert, vals, xor_term)
        return cache[mc]

    # Every macrocell the DEVICE has, not a hardcoded 1..64: the ATF1502AS has
    # 32, and `range(1, 65)` walked off the end of it.
    regs = [mc for mc in dev._d["macrocells"]
            if _is_registered(dev, fuses, mc)]
    state = {mc: 0 for mc in regs}
    prev_clk = {}                                        # PT-clocked reg -> last clk
    trace = []
    for cyc in range(cycles):
        cur = {src: input_at(src, cyc) for src in inputs}
        cache = {}
        nxt = {}
        for mc in regs:
            terms = cascade_cover(dev, fuses, mc)
            inv, xor_term = _xor_config(dev, fuses, mc)
            vals = {s: source_value(s, state, cache)
                    for t in list(terms) + ([xor_term] if xor_term else [])
                    if t != "VCC" for s, _ in t}
            rawsum = eval_cover(terms, False, vals)      # un-inverted OR of the sum
            if _is_toggle(dev, fuses, mc):
                nv = rawsum ^ state[mc]                  # D = E ⊕ Q
            else:
                nv = eval_cover(terms, inv, vals, xor_term)
            # A transparent LATCH is level-sensitive, not edge-triggered: while its
            # gate is high Q follows D, and when the gate is low Q holds. The gate
            # travels the same path a clock does -- PT4 when `pt4_func=clk`,
            # otherwise the selected global net -- so it is read here from
            # whichever of the two this macrocell uses.
            #
            # Sampled, not transparent WITHIN a cycle: `mc_value` returns a
            # storage cell's stored Q, so a latch read by other logic in the same
            # cycle shows its PREVIOUS value and the new one appears a cycle later.
            # For a latch that drives its own pad -- what `tests/dlatch/` tests -- that is
            # exact. For a latch feeding an internal cone it is a one-cycle skew,
            # and this simulator is not the instrument for that design.
            if _is_latch(dev, fuses, mc):
                gate = _ptclk_term(dev, fuses, mc)
                if gate is not None:
                    gv = eval_cover([gate], False,
                                    {s: source_value(s, state, cache)
                                     for s, _ in gate})
                else:
                    src, inv = _gclk_source(dev, fuses, mc)
                    gv = source_value(src, state, cache) ^ (1 if inv else 0)
                if not gv:
                    nv = state[mc]                       # gate low: hold Q
                nxt[mc] = nv
                continue
            # product-term clock: capture D only on a RISING edge of the PT4 clock;
            # otherwise the register holds. (A global-clock register has no PT4 clock
            # term and captures every cycle, as before.)
            ptc = _ptclk_term(dev, fuses, mc)
            if ptc is not None:
                clkv = eval_cover([ptc], False,
                                  {s: source_value(s, state, cache) for s, _ in ptc})
                if not (prev_clk.get(mc, 0) == 0 and clkv == 1):
                    nv = state[mc]                       # no rising edge: hold Q
                prev_clk[mc] = clkv
            # clock enable: the register captures D only while the PT4 enable term
            # is true, and holds Q otherwise. Same row as the PT clock above and
            # mutually exclusive with it (`pt4_func` picks which), so the two
            # branches can never both fire.
            cet = _ce_term(dev, fuses, mc)
            if cet is not None:
                cev = eval_cover([cet], False,
                                 {s: source_value(s, state, cache) for s, _ in cet})
                if not cev:
                    nv = state[mc]                       # disabled: hold Q
            # async set ($_DFF_PP1_): while the PT5 set term is true, Q is forced to
            # 1 regardless of D/clock (asynchronous, from the current inputs).
            aset = _async_set_term(dev, fuses, mc)
            if aset is not None:
                sv = {s: source_value(s, state, cache) for s, _ in aset}
                if eval_cover([aset], False, sv):
                    nv = 1
            nxt[mc] = nv
        state = nxt
        # A watched cell that is not storage is combinational: its value is
        # evaluated from the new state and this cycle's inputs, so an output
        # like `y = q & b` over a buried register can be watched directly.
        after = {}
        trace.append({mc: state[mc] if mc in state else mc_value(mc, state, after)
                      for mc in watch})
    return trace


def xor_pt_term(dev, fuses, mc):
    """The PT2 operand of the macrocell XOR, or ``None`` when PT2 is in the sum.

    ``pt2_mux=xor`` routes PT2 to the XOR's second input instead of the OR gate,
    so the cell computes ``sum ⊕ PT2``. **It only does so together with
    ``xor_invert=off``** — with ``xor_invert=on`` the same fuse combination drops
    PT2 entirely and the cell is just ``sum``
    (/opt/prjbureau/docs/options/logic.rst, and the 32-combination hardware sweep
    in /opt/prjbureau/notes/xor.txt). Setting one without the other silently
    loses logic, so both are required here.
    """
    d = dev._d
    mcd = d["macrocells"][mc]
    p2 = mcd.get("pt2_mux")
    if p2 is None or dev.value_name(p2, extract_field(fuses, p2)) != "xor":
        return None
    xf = mcd["xor_invert"]
    if dev.value_name(xf, extract_field(fuses, xf)) != "off":
        return None                                     # PT2 dropped, not XOR'd
    block = mcd["block"]
    inv_pp = {v: k for k, v in d["blocks"][block]["pterm_points"].items()}
    a, b = mcd["pterm_ranges"]["PT2"]
    if 1 not in fuses[a:b]:
        return None                                     # constant-0 row
    return sorted(resolve_net(dev, block, inv_pp[i], fuses)
                  for i in range(b - a) if fuses[a + i] == 0)


def _xor_config(dev, fuses, mc):
    """``(invert, xor_term)`` for a macrocell.

    ``xor_invert`` does double duty: on its own it inverts the sum, but when
    ``pt2_mux=xor`` it is what *enables* the PT2 XOR — and then it is NOT an
    inversion. Deriving both from one place keeps the two readings from being
    conflated, which is how MC17 decoded wrong twice over.
    """
    xt = xor_pt_term(dev, fuses, mc)
    if xt is not None:
        return False, xt
    xf = dev._d["macrocells"][mc]["xor_invert"]
    return dev.value_name(xf, extract_field(fuses, xf)) == "off", None


def output_function(dev, fuses, mc):
    """Return ``(terms, invert, xor_term)`` for a driven macrocell: its
    product-term cover, whether the XOR inverts the sum, and the PT2 XOR operand
    (``None`` unless ``pt2_mux=xor``). ``invert`` and ``xor_term`` are mutually
    exclusive — see :func:`_xor_config`."""
    decode_cover(dev, fuses)[mc]          # KeyError: this cell drives nothing
    # The cascade chain is part of the sum. Reading only the cell's own terms
    # would drop every term on an expander below it (a correct `wide6` would
    # fail `jedwalk` on 2 343 of 4 096 rows).
    terms = cascade_cover(dev, fuses, mc)
    invert, xor_term = _xor_config(dev, fuses, mc)
    return terms, invert, xor_term


def eval_cover(terms, invert, values, xor_term=None):
    """Evaluate a decoded output. ``values`` maps ``source`` → 0/1; ``terms`` is a
    list of ``"VCC"`` / ``[(source, 'P'|'N'), ...]``; ``invert`` flips the sum;
    ``xor_term`` (when given) is XORed into it — the ``pt2_mux=xor`` path."""
    def _and(term):
        bit = 1
        for source, pol in term:
            v = values[source]
            bit &= v if pol == "P" else (1 - v)
        return bit

    total = 0
    for term in terms:
        if term == "VCC":
            total = 1
            break
        total |= _and(term)
    if xor_term is not None:
        total ^= _and(xor_term)
    return (1 - total) if invert else total


def truth_table(dev, fuses, mc, source_order):
    """Full truth table of a driven macrocell over ``source_order`` (list of
    input sources), as ``{input_tuple: output_bit}``."""
    terms, invert, xor_term = output_function(dev, fuses, mc)
    table = {}
    for combo in product((0, 1), repeat=len(source_order)):
        values = dict(zip(source_order, combo))
        table[combo] = eval_cover(terms, invert, values, xor_term)
    return table
