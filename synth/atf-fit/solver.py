"""Joint place + route — one solver instance, optimal or provably-UNSAT.

Placement (which macrocell drives each output) and routing (which UIM switch
carries each array input) are coupled: an output can only live in a block its
input sources can reach, and a block's 40 UIM switches are shared. This module
solves them together with z3:

  * z3 assigns each output a macrocell (forced to a pinned pad, or free over the
    package's assignable I/O), enforcing distinct macrocells and the per-cell
    product-term budget, with per-output domains pre-pruned to blocks each output
    can *possibly* route into;
  * routing feasibility (the global UIM matching within each block) is checked by
    the router's bipartite matcher and fed back as **no-good clauses** (CEGAR): a placement
    whose block can't route is excluded and the solve retried.

The result is a logic-level placement for ``assemble.assemble_logic``. If no
placement routes, z3 reports UNSAT — a *provable* "does not fit", not a crash.

Design input (physical-literal cover, i.e. what ``assemble_logic`` consumes):

    {
      "inputs":  {"a": {"pin": 2}, "b": {"pin": 3}},   # pin forced (free: None)
      "outputs": {"y": {"pin": 44,                      # forced MC; None = free
                        "cover": [[("a","P"), ("b","P")]]}},  # SOP product terms
    }
"""

import os
import random
import sys
import time

import z3

import goe

import router
from assemble import CLOCK_PIN_TO_GCLK, jtag_pad_macrocells
from model import Device

__all__ = ["place_and_route", "PlaceRouteUnsat"]


class PlaceRouteUnsat(Exception):
    """No legal placement+routing exists (z3 proved UNSAT)."""


class _WhySolver(z3.Solver):
    """A z3 solver that keeps, beside each assertion, the sentence saying why it
    is there (``add(..., why=...)``). Nothing reads them unless the placement has
    no solution; then `explain` names a smallest set that already conflicts, in
    words. An assertion added without a ``why`` -- a flag's
    definition, a preference gated by an assumption -- is taken as given and is
    never part of an explanation. The z3 calls are exactly those of a plain
    ``z3.Solver``, so no fit changes."""

    def __init__(self):
        super().__init__()
        self.whys = []

    def add(self, *exprs, why=None):
        self.whys += [(e, why) for e in exprs]
        super().add(*exprs)

    def explain(self, timeout_s=60):
        """The reasons in a minimised unsat core, or None if z3 cannot give one
        within ``timeout_s``."""
        chk = z3.Solver()
        chk.set("core.minimize", True)
        chk.set("timeout", timeout_s * 1000)
        track = []
        for e, why in self.whys:
            if why is None:
                chk.add(e)
            else:
                t = z3.Bool(f"why_{len(track)}")
                chk.add(z3.Implies(t, e))
                track.append((t, why))
        if chk.check(*[t for t, _ in track]) != z3.unsat:
            return None
        core = {str(t) for t in chk.unsat_core()}
        out = []
        for t, why in track:
            if str(t) in core and why not in out:
                out.append(why)
        return out


# Placement on a nearly-full part can run for many minutes. Set ATF_FIT_VERBOSE=1
# to watch it: which stage is running, how many block hints have been tried, and
# which block keeps failing to route. Silence for tens of minutes is the one thing
# a fitter should never do.
_VERBOSE = bool(os.environ.get("ATF_FIT_VERBOSE"))
# ATF_FIT_PIN_NODE forces a BURIED NODE onto a named macrocell.
# INSTRUMENTATION ONLY, off by default and never set by the flow.
#
#   ATF_FIT_PIN_NODE=MC12                 pin the design's sole node
#   ATF_FIT_PIN_NODE='$w$or$8$y=MC12,x=MC9'   pin nodes by name
_PIN_NODE = os.environ.get("ATF_FIT_PIN_NODE", "").strip()


def _pin_node_for(nname, nodes):
    """The macrocell ATF_FIT_PIN_NODE forces for ``nname``, or None."""
    if not _PIN_NODE:
        return None
    if "=" not in _PIN_NODE:
        # bare "MC<n>": only meaningful when the design has exactly one node
        if len(nodes) != 1:
            raise ValueError(
                f"ATF_FIT_PIN_NODE={_PIN_NODE!r} is a bare macrocell but this "
                f"design has {len(nodes)} nodes; use 'name=MC<n>,...'")
        return _PIN_NODE
    for part in _PIN_NODE.split(","):
        name, _, mc = part.partition("=")
        if name.strip() == nname:
            return mc.strip()
    return None

# ATF_FIT_HINT_CORE=1 asserts each cell's block hint under its OWN assumption
# literal, so an UNSAT placement yields an unsat CORE naming the few cells that
# actually conflict -- and the hinter can then cut every assignment agreeing on
# those cells, instead of one point of a ~10^33 space per round. Off by default;
# see the exclusion site below for the soundness rule.
_HINT_CORE = bool(os.environ.get("ATF_FIT_HINT_CORE"))

# ATF_FIT_RELAX=n drops the n weakest preferences BEFORE the search starts.
# Diagnostic: the ladder below only relaxes once the hinter is EXHAUSTED, which
# on a ~10^33 hint space never happens -- so the "preferences" are hard
# constraints in practice. This says what the answer would be without them.
_RELAX = int(os.environ.get("ATF_FIT_RELAX", "0"))

# ---------------------------------------------------------------------------
# THE BLOCK HINTER IS OFF BY DEFAULT, AND IS KNOWN HARMFUL.
#
# It is a warm start (see `_BlockHinter`). It never wins on the designs here, and
# on `tests/sharecnt` it turns a fit into a timeout: there every placement solves
# in 0.0s and all the time goes to ROUTING refutations, so a placement warm start
# can only get in the way. `exclude()` cuts one point at a time, so the hinter
# re-proposes assignments the router has already refuted -- the very failure the
# comment at the routing exclusion site warns about.
#
# ATF_FIT_HINT=1 re-enables it. Do not turn it on expecting a speed-up.
_HINT = bool(os.environ.get("ATF_FIT_HINT"))
# ATF_FIT_NOHINT=1 overrides ATF_FIT_HINT.
# ATF_FIT_TIMEOUT=<sec> bounds each solver call so a run fails predictably
# instead of never returning.
_NOHINT = bool(os.environ.get("ATF_FIT_NOHINT"))
_USE_HINT = _HINT and not _NOHINT
# The boolean-matrix placement encoding (see _OneHotPlacement) is the DEFAULT:
# ~15-20x the solver throughput of the integer encoding on `tests/spichip`, and
# slightly faster on small designs. ATF_FIT_INT_ENCODING=1 selects the integer
# encoding, kept for A/B comparison -- it is not a fallback for any known
# failure.
_ONEHOT = not os.environ.get("ATF_FIT_INT_ENCODING")

# ATF_FIT_CONSTRUCTIVE=1 replaces the z3 decision procedure with a CONSTRUCTIVE
# placer: partition cells into blocks by shared-input affinity, fill macrocells
# within each block, route, and repair locally on failure. On `tests/spichip` the
# exact approach is `unknown` at 600 s under both encodings; heuristics settle
# it.
_CONSTRUCTIVE = bool(os.environ.get("ATF_FIT_CONSTRUCTIVE"))
_GREEDY_RESTARTS = int(os.environ.get("ATF_FIT_RESTARTS", "40"))
_TIMEOUT = int(os.environ.get("ATF_FIT_TIMEOUT", "0"))
# ATF_FIT_POINT_CUTS=1 makes a routing failure cut only the exact placement that
# failed, instead of every placement that repeats its Hall set. Kept for A/B
# measurement.
_POINT_CUTS = bool(os.environ.get("ATF_FIT_POINT_CUTS"))
_T0 = time.time()


def _log(msg):
    if _VERBOSE:
        print(f"[fit {time.time() - _T0:7.1f}s] {msg}", file=sys.stderr, flush=True)


PT_NAMES = ["PT1", "PT2", "PT3", "PT4", "PT5"]
PT_BUDGET = len(PT_NAMES)

# -- cascade chain -----------------------------------------------------------
#
# A cone wider than one macrocell's sum spills onto **cascade expanders**:
# neighbouring macrocells whose sum is fed onto the cascade chain (`cas_mux=sum`)
# instead of their own output path. The chain runs **MC<n> -> MC<n+1>** and its
# input is *implicitly ORed* into the next macrocell's sum, so a consumer needs no
# cascade config of its own — see `designs/wide6` (5+1) and `designs/wide11`
# (5+5+1, depth > 1).
#
# Consequences encoded below:
#   * expanders sit at MC(n-1), MC(n-2), ... immediately *below* their consumer;
#   * the whole chain must lie in ONE block (blocks are MC 1-16/17-32/33-48/49-64),
#     so a consumer at block
#     offset `o` can carry at most `o` expanders;
#   * an expander occupies a whole macrocell — nothing else may be placed there;
#   * an expander gives its full five product terms to the sum.
BLOCK_SIZE = 16
CASCADE_PT = PT_BUDGET                       # an expander contributes all 5 PTs


def _mc_num(mc):
    return int(mc[2:])


def _expanders_needed(n_terms, own_capacity):
    """How many cascade expanders a cover of ``n_terms`` needs."""
    if n_terms <= own_capacity:
        return 0
    return -(-(n_terms - own_capacity) // CASCADE_PT)      # ceil division


def _uses_pt5(spec):
    """Whether the cell spends PT5 on a non-sum function — an OE term (tri-state)
    or an async-set term (a $_DFF_PP1_, ``pt5_func=as``). The two are mutually
    exclusive: PT5 is a single product term."""
    return bool(spec.get("oe") or (spec.get("registered") or {}).get("async_set"))


def _uses_pt4(spec):
    """Whether the cell spends PT4 — on a product-term clock (``pt4_func=clk``, a
    register clocked off an array signal instead of a global clock net) or on a
    clock enable (``pt4_func=ce``, the register holds while the term is false).

    The two are the SAME physical product term and differ only in ``pt4_func``, so
    a cell can have one or the other, never both; `pack` refuses to add a clock
    enable to a PT-clocked register."""
    reg = spec.get("registered") or {}
    return bool(reg.get("ptclk") or reg.get("ce"))


def _own_capacity(spec):
    """Product terms the cell's own sum can hold. An OE or async-set term costs PT5;
    a product-term clock costs PT4."""
    return len(_sum_rows(spec))


def _sum_rows(spec, hosting=False):
    """The PT rows this cell's own sum may actually use, in order.

    Counting the rows is not the same as knowing WHICH rows, and conflating the
    two was a live defect: `build_cell` laid the cover down on ``PT_NAMES[0:n]``
    while `_own_capacity` only *subtracted* the rows spent on other functions. The
    arithmetic agrees whenever the spent row is the LAST one (PT5 for an OE), so
    tri-state was fine — but a product-term clock spends PT4, and a 4-term cone
    then wrote its fourth term onto PT4, over the clock. `_release_pterms_into_sum`
    followed by flipping ``pt4_mux`` from ``clk_ce`` to ``sum``, so the assembled
    macrocell lost its clock entirely and fell back to the template's GCLK2 — a
    wrong-on-silicon bitstream emitted with no error (`designs/ptclk4`, the gate in
    `test/test_ptclk.py`). Deriving the rows here, once, keeps the two answers from
    disagreeing.

    ``hosting`` means the cell publishes a foldback, which spends PT1.
    """
    rows = list(PT_NAMES)
    if hosting:
        rows.remove("PT1")                                # PT1 -> the FLB column
    if _uses_pt4(spec):
        rows.remove("PT4")                                # PT4 -> clock or enable
    if _uses_pt5(spec):
        rows.remove("PT5")                                # PT5 -> OE or async-set
    return rows


def can_host_foldback(spec):
    """Whether this cell has a spare product term to publish a foldback from.

    A publisher spends **PT1** — that row leaves the cell's own sum and goes onto
    the block-local ``MC<n>_FLB`` column instead. So any cell using strictly fewer
    terms than its capacity can carry a publisher for free, keeping its own job on
    PT2-PT5 — even a registered, async-set, pad-driving output.

    Cells that spill onto the cascade chain are excluded — their cover is packed
    from PT1 upward across the chain, so there is no spare row to give away.
    """
    cap = _own_capacity(spec)
    return (len(spec["cover"]) < cap
            and _expanders_needed(len(spec["cover"]), cap) == 0)


class _BlockHinter:
    """Generates candidate **block** assignments, cheaply, to warm-start placement.

    **OFF BY DEFAULT — MEASURED HARMFUL.** The reasoning below is sound about
    *why* block assignment is the cheap part; what it does not anticipate is an
    instance where placement is already trivial and ROUTING is the bottleneck,
    where warm-starting the placement only feeds the router assignments it has
    already refuted (`tests/sharecnt`). Enable with `ATF_FIT_HINT=1`; see the
    flag block near the top of this file.

    Placement is slow for a reason that is not the packing: almost every
    constraint that decides whether a placement *routes* depends only on which
    block a cell lands in — the block's 40 UIM switches are what its sources
    compete for — while z3 is searching over 64 macrocells per cell. Assigning
    blocks alone is a 4-valued problem and solves in milliseconds; assigning
    macrocells within a block is then nearly unconstrained.

    So: solve the block relaxation first (capacity, fan-in, foldback locality,
    pinned outputs), hand the answer to the real model as an **assumption**, and
    let it fill in macrocells. If that hint cannot be extended or does not route,
    cut it here and produce another.

    This is only a hint — the main solver keeps every real constraint, and if the
    hinter runs out the search falls back to unhinted solving. It can therefore
    never change *whether* a design fits, only how fast the answer arrives.
    """

    def __init__(self, dev, cells, foldbacks, blocks, cap, pinned_block,
                 readers_of_sig, n_exp, hostable, fanin_limit):
        self.blocks = blocks
        self.names = list(cells) + list(foldbacks)
        self.s = z3.Solver()
        self.v = {n: z3.Int(f"blk_{n}") for n in self.names}
        for n in self.names:
            self.s.add(self.v[n] >= 0, self.v[n] < len(blocks))
        for o, b in pinned_block.items():
            self.s.add(self.v[o] == blocks.index(b))
        for i, b in enumerate(blocks):
            # macrocells: one per cell, plus its expanders, plus any publisher
            # that could not ride along on a cell in this block
            self.s.add(z3.Sum(
                [z3.If(self.v[n] == i, 1 + n_exp[n], 0) for n in cells]
                + [z3.If(z3.And(self.v[f] == i,
                                *[self.v[f] != self.v[c] for c in cells]), 1, 0)
                   for f in foldbacks]) <= cap[b])
            fan = []
            for sig, users in readers_of_sig.items():
                flag = z3.Bool(f"blkfan_{b}_{sig}")
                self.s.add(flag == z3.Or([self.v[u] == i for u in users]))
                fan.append(flag)
            if len(fan) > fanin_limit:
                self.s.add(z3.AtMost(*fan, fanin_limit))
        for f, spec in foldbacks.items():       # a foldback is block-local
            for n, cs in cells.items():
                if f in {x for t in cs["cover"] for x, _ in t}:
                    self.s.add(self.v[n] == self.v[f])

    def next(self):
        if self.s.check() != z3.sat:
            return None
        m = self.s.model()
        return {n: self.blocks[m[self.v[n]].as_long()] for n in self.names}

    def exclude(self, hint, only_block=None, cells=None):
        """Cut a hint. ``only_block`` narrows the cut to the cells in one block —
        the useful case, since a routing failure indicts that block alone.
        ``cells`` narrows it to an explicit set, e.g. an unsat core."""
        lits = [self.v[n] == self.blocks.index(b) for n, b in hint.items()
                if (cells is None or n in cells)
                and (only_block is None or b == only_block)]
        if lits:
            self.s.add(z3.Not(z3.And(lits)))


class _IntPlacement:
    """Placement as ONE INTEGER per entity — the original encoding.

    Every structural question becomes an arithmetic equality atom, and the
    all-different is `z3.Distinct` over integers packed into a nearly equal number
    of slots. `tests/spichip` is UNDECIDED at 600 s under this encoding even with
    the search layer removed. Selected by ATF_FIT_INT_ENCODING=1.
    """

    kind = "int"

    def __init__(self, s, dom, mc_list, why_dom):
        self.s, self.dom, self.mc_list = s, dom, mc_list
        self.mc_id = {m: i for i, m in enumerate(mc_list)}
        self.v = {n: z3.Int(f"mc_{n}") for n in dom}
        for n, d in dom.items():
            s.add(z3.Or([self.v[n] == self.mc_id[m] for m in d]), why=why_dom(n))

    def eq(self, n, m):
        return (self.v[n] == self.mc_id[m]) if m in self.dom[n] else z3.BoolVal(False)

    def same(self, a, b):
        return self.v[a] == self.v[b]

    def in_block(self, n, blk, block_of):
        lits = [self.eq(n, m) for m in self.dom[n] if block_of[m] == blk]
        return z3.Or(lits) if lits else z3.BoolVal(False)

    def distinct(self, names, what):
        vs = [self.v[n] for n in names]
        if len(vs) > 1:
            self.s.add(z3.Distinct(vs), why=f"a macrocell holds at most one {what}")

    def value(self, model, n):
        return self.mc_list[model[self.v[n]].as_long()]


class _OneHotPlacement:
    """Placement as a BOOLEAN MATRIX — `x[entity][macrocell]`.

    Same constraints, different representation. Three things change, and all of
    them move work out of the integer theory and into the SAT core:

      * an illegal (entity, macrocell) pair simply HAS NO VARIABLE, where the
        integer encoding had to be told so with a disjunction of equalities;
      * "is this entity in block B?" is a plain `Or` of booleans, not a 16-way
        disjunction of `var == const`;
      * all-different becomes at-most-one per macrocell — a cardinality
        constraint the SAT core propagates directly, instead of `Distinct` over
        integers, which is a near-perfect matching in disguise.
    """

    kind = "onehot"

    def __init__(self, s, dom, mc_list, why_dom):
        self.s, self.dom, self.mc_list = s, dom, mc_list
        self.x = {n: {m: z3.Bool(f"x_{n}_{m}") for m in d} for n, d in dom.items()}
        for n, d in dom.items():
            col = [self.x[n][m] for m in d]
            s.add(z3.Or(col), why=why_dom(n))                  # at least one
            if len(col) > 1:
                s.add(z3.AtMost(*col, 1))                      # at most one
        self._same = {}

    def eq(self, n, m):
        return self.x[n].get(m, z3.BoolVal(False))

    def same(self, a, b):
        """`a` and `b` on the SAME macrocell, as a reusable named flag."""
        key = (a, b) if a <= b else (b, a)
        if key not in self._same:
            common = [m for m in self.dom[key[0]] if m in self.x[key[1]]]
            f = z3.Bool(f"same_{key[0]}_{key[1]}")
            self.s.add(f == (z3.Or([z3.And(self.x[key[0]][m], self.x[key[1]][m])
                                    for m in common])
                             if common else z3.BoolVal(False)))
            self._same[key] = f
        return self._same[key]

    def in_block(self, n, blk, block_of):
        lits = [self.x[n][m] for m in self.dom[n] if block_of[m] == blk]
        return z3.Or(lits) if lits else z3.BoolVal(False)

    def distinct(self, names, what):
        for m in self.mc_list:
            col = [self.x[n][m] for n in names if m in self.x[n]]
            if len(col) > 1:
                self.s.add(z3.AtMost(*col, 1), why=f"{m} holds at most one {what}")

    def value(self, model, n):
        for m in self.dom[n]:
            if z3.is_true(model.eval(self.x[n][m], model_completion=True)):
                return m
        raise PlaceRouteUnsat(f"{n}: model selected no macrocell")


def negedge_chain_pairs(cells, fb_names=()):
    """``[(producer, consumer), ...]`` for falling-edge shift stages.

    A register clocked on the FALLING edge whose data comes from ANOTHER
    falling-edge register on the SAME clock pin can miscapture on this device:
    the consumer intermittently captures the producer's NEW value instead of its
    old one. Measured on an ATF1504AS clocked from the TL866, 48 000 vectors per
    condition:

        negclk  consumer reads the producer's pad, SAME block ... 28.4 / 9 600
        negfar  consumer in a DIFFERENT block ....................  2.0 / 9 600
        posclk  identical but posedge (one fuse) ................   0.0 / 9 600

    So the fix is placement: keep consecutive falling-edge stages out of one
    block. Adding logic depth does NOT work -- `negdly` put a cascade in the
    cover and moved 28.4 to 21.6 (2.2 sigma), because a cascade does not delay
    the EARLIEST arrival of the producer at the consumer's D input.

    Only DIRECT literal reads are returned. A consumer that reaches its producer
    through a foldback publisher is already pinned into the publisher's block by
    the foldback rule and cannot be split by placement at all; that case is not
    detected here.
    """
    pairs = []
    for cname, cspec in sorted(cells.items()):
        creg = cspec.get("registered") or {}
        if not creg.get("clock_invert"):
            continue
        srcs = {sig for term in (cspec.get("cover") or []) for sig, _pol in term}
        for pname in sorted(srcs):
            if pname == cname or pname in fb_names or pname not in cells:
                continue
            preg = cells[pname].get("registered") or {}
            if not preg.get("clock_invert"):
                continue
            if preg.get("clock_pin") != creg.get("clock_pin"):
                continue                      # different net: different invert fuse
            pairs.append((pname, cname))
    return pairs


def _chain_mcs(mc, k):
    """The k expander macrocells below ``mc``, farthest first: MC(n-k)..MC(n-1)."""
    n = _mc_num(mc)
    return [f"MC{n - i}" for i in range(k, 0, -1)]


def _chain_fits_block(mc, k):
    """A chain may not cross a block boundary."""
    return (_mc_num(mc) - 1) % BLOCK_SIZE >= k


def _io_macrocells(dev):
    """MCs that can drive a package pin on TQFP44, as {mc: pad}.

    A pad is a drivable output when its macrocell has an output-enable mux and
    the pad is bonded on the package. The only pads to exclude are the four JTAG
    pins, which are reserved while JTAG is enabled (the default) — the rest of
    the special-function pads (PD1/PD2 and the CLK3 I/O pad) are ordinary
    general-purpose I/O whenever their special function is off. (Dedicated-input pads — the CLK1/CLK2/CLR/OE
    pins — have no macrocell/oe_mux, so the oe_mux test already drops them.)

    All 28 general-purpose I/O are returned, including pin 25 (pad M46) — whose
    macrocell fields are reconstructed in ``model._DB_PATCHES`` (see test_mc46).
    """
    d = dev._d
    pinmap = dev.pinmap                              # pad -> pin
    jtag = {d["specials"][f] for f in ("TDI", "TMS", "TCK", "TDO")}
    out = {}
    for mc_name, mc in d["macrocells"].items():
        pad = mc.get("pad")
        if (isinstance(mc.get("oe_mux"), dict) and pad in pinmap
                and pad not in jtag):
            out[mc_name] = pad
    return out


def _mc_of_pad(dev, io_mcs, pad):
    mc = next((m for m, p in io_mcs.items() if p == pad), None)
    if mc is None:
        raise PlaceRouteUnsat(f"pad {pad} is not a drivable I/O pad")
    return mc


def _pad_of_pin(dev, pin):
    for pad, p in dev.pinmap.items():
        if int(p) == int(pin):
            return pad
    raise ValueError(f"pin {pin} is not an I/O pin on {dev.package}")


def _jtag_macrocells(dev):
    """The four macrocells sitting behind the JTAG pads (TDI/TMS/TCK/TDO).

    Their **pads** are reserved while JTAG is on, but the macrocells behind them
    are ordinary logic and can hold a buried cell whose result reaches the array
    through ``MC<n>_FB`` — provided the output driver stays off (``oe_mux=GND``),
    which `assemble` enforces unconditionally. Excluding them would cost four of
    the sixty-four macrocells.
    """
    return set(jtag_pad_macrocells(dev))


def _placeable_macrocells(dev):
    """All MCs a cell may be placed on: those with an output-enable mux, so the
    macrocell config applies uniformly. A superset of the drivable-pin set
    (:func:`_io_macrocells`) — it also includes the 32 buried MCs a node hides in
    and the four JTAG-pad MCs (buried use only; see :func:`_jtag_macrocells`)."""
    return [n for n, m in dev._d["macrocells"].items()
            if isinstance(m.get("oe_mux"), dict)]


def _buried_macrocells(dev, used_pads=(), output_pads=()):
    """Macrocells a buried node may live on.

    First choice is the 32 whose pad is not bonded on TQFP44 — a node there is
    invisible outside the chip. 32 is not many: `tests/spichip` alone has 47
    internal registers. So a macrocell behind a **bonded pad the design never
    mentions** is offered too; `assemble` forces its driver off, so the pin is
    not driven.

    **A macrocell whose pad is a design INPUT is offered too** (last tier). The
    pad feeds the array; the macrocell behind it is ordinary logic reachable
    through ``MC<n>_FB``, and its driver is forced to ``oe_mux=GND`` in
    ``assemble`` so it never fights whatever is wired to the pin — exactly the
    JTAG-pad treatment. Such a cell may even publish a foldback.

    Pads carrying a design **output** stay excluded: that macrocell is the output.
    """
    pinmap = dev.pinmap
    used = set(used_pads)
    out_pads = set(output_pads or ())
    jtag = _jtag_macrocells(dev)
    unbonded, spare, input_pads = [], [], []
    for m in _placeable_macrocells(dev):
        pad = dev._d["macrocells"][m].get("pad")
        if pad not in pinmap or m in jtag:
            # Unbonded, or a JTAG pad whose driver is forced off — either way the
            # node is invisible outside the chip, so both are first choice.
            unbonded.append(m)
        elif pad not in used:
            spare.append(m)
        elif pad not in out_pads:
            input_pads.append(m)                          # driver forced off
    return unbonded + spare + input_pads


def warn_negedge_chain(place, pairs, block_of):
    """Warn (to stderr, always) for every falling-edge shift chain in the design.

    This does NOT recommend a placement, because none is known to be safe.
    Measured on an ATF1504AS clocked from the TL866, 48 000 vectors per
    placement:

        Q@44 blkA -> S@43 blkA  (negclk) .....  28.4 errors / 9 600
        Q@44 blkA -> S@25 blkC  (negfar) .....   2.0
        Q@10 blkB -> S@42 blkA  (negauto) ... 100.6

    The middle one is cross-block and the last one is cross-block too, and they
    differ by 50x. **Block adjacency is not the variable**, so the fitter does not
    steer placement: splitting the stages across blocks (`negauto`) came out 3.5x
    worse than `negclk`.

    So the warning is: this construct miscaptures intermittently on this device,
    its rate swings at least 50x with placement, and which placement is safe
    cannot be predicted.

    Returns the pairs it warned about, so tests can assert rather than scrape.
    """
    for a, b in pairs:
        print(f"WARNING: falling-edge shift {a} -> {b} ({place[a]} block "
              f"{block_of[place[a]]} -> {place[b]} block {block_of[place[b]]}). "
              f"A register clocked on the falling edge whose data comes from "
              f"another such register is a HOLD RACE on this device: measured "
              f"2.0 to 100.6 miscaptures per 9 600 vectors across three "
              f"placements. The error rate is strongly "
              f"placement-dependent and NOT predictable from block adjacency. "
              f"The bitstream is logically correct and readback `verify` CANNOT "
              f"detect this -- the part miscaptures intermittently.",
              file=sys.stderr, flush=True)
    return list(pairs)


def _block_coupling_conflict(cells, foldbacks, readers_of, dom, block_of):
    """Why the foldback block coupling cannot be met, or None if it can.

    A publisher and every reader of its column must share one block (the
    ``MC<n>_FLB`` column is block-local), and sharing a block is transitive, so
    each connected group of publishers and readers needs ONE block that every
    member's domain reaches. For this constraint family alone that test is
    exact: an empty intersection is a proof, and the answer names the members
    that force it and the columns that link them.
    """
    adj = {}
    for fb in sorted(readers_of):
        for r in sorted(readers_of[fb]):
            adj.setdefault(fb, []).append(r)
            adj.setdefault(r, []).append(fb)
    blocks_of = {n: {block_of[m] for m in dom[n]} for n in adj}

    def where(n):
        spec = cells.get(n) or foldbacks.get(n) or {}
        what = f"column {n}'s publisher" if n in foldbacks else n
        blks = "/".join(sorted(blocks_of[n]))
        if spec.get("pin") is not None:
            return f"{what}'s pin puts it in block {blks}"
        if spec.get("mc") is not None:
            return f"{what} is fixed to {spec['mc']}, in block {blks}"
        return f"{what} can only be in block {blks}"

    seen = set()
    for start in sorted(adj):
        if start in seen:
            continue
        group, todo = [], [start]
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                group.append(n)
                todo.extend(adj[n])
        if set.intersection(*(blocks_of[n] for n in group)):
            continue
        group.sort()
        pair = next(((x, y) for i, x in enumerate(group) for y in group[i + 1:]
                     if not blocks_of[x] & blocks_of[y]), None)
        fix = ("Put them in one block, or fit with ATF_FIT_CONSTRUCTIVE=1, whose "
               "placer installs a copy of a column in every block that reads it.")
        if pair is None:
            return ("a foldback column is read only in its publisher's block, so "
                    f"{', '.join(group)} must share one block, and no block is "
                    f"open to all of them: "
                    + "; ".join(where(n) for n in group
                                if blocks_of[n] != set(block_of.values()))
                    + f". {fix}")
        x, y = pair
        prev, todo = {x: None}, [x]            # shortest link from x to y
        while y not in prev:
            nxt = []
            for n in todo:
                for m in adj[n]:
                    if m not in prev:
                        prev[m] = n
                        nxt.append(m)
            todo = nxt
        path, n = [], y
        while n is not None:
            path.append(f"column {n}" if n in foldbacks else n)
            n = prev[n]
        return (f"a foldback column is read only in its publisher's block, but "
                f"{where(x)} and {where(y)}, and they are linked: "
                f"{' - '.join(reversed(path))}. {fix}")
    return None


def _goe_enables(design):
    """Enable signals that need a GOE net -> the outputs they drive.

    An enable too wide for PT5 lives in a macrocell and reaches the pads over one
    of the six global nets (:mod:`goe`). Distinct signals need
    distinct nets; outputs SHARING an enable share one net, which is the point of
    the hardware.
    """
    users = {}
    for name, spec in design["outputs"].items():
        sig = spec.get("oe_goe")
        if sig:
            users.setdefault(sig, []).append(name)
    return users


def place_and_route(dev, design):
    """Return a logic-level placement for ``assemble_logic`` (or raise).

    Places **outputs** (drive a package pin) and **buried nodes** (drive no pin;
    feed the array through ``MC<n>_FB``) jointly. Because the UIM is globally
    connected — every macrocell feedback is reachable from all four blocks — a
    cell may be placed on *any* macrocell with no source-reachability pruning;
    the only routing constraint is the per-block UIM matching, verified in the
    CEGAR loop.
    """
    # A FRESH z3 context for every fit. Every z3 term below lives in z3's one
    # process-wide context, which keeps whatever earlier fits built, and that
    # changes the search: `designs/cnt5` fitted after `cnt4` would come out as a
    # different bitstream from its fresh-process fit. `make` fits one design per
    # process; the gates fit many.
    # `_main_ctx` is private to z3, so a z3 that renames it must fail here rather
    # than quietly bring the order dependence back. Gate: test_determinism.py C.
    if not hasattr(z3.z3, "_main_ctx"):
        raise RuntimeError("z3.z3._main_ctx is gone: place_and_route cannot "
                           "start from a fresh z3 context")
    z3.z3._main_ctx = None
    io_mcs = _io_macrocells(dev)                          # {mc: pad} drivable pins
    mc_list = sorted(_placeable_macrocells(dev), key=lambda m: int(m[2:]))
    mc_id = {m: i for i, m in enumerate(mc_list)}
    block_of = {m: dev._d["macrocells"][m]["block"] for m in mc_list}

    outputs = design["outputs"]
    nodes = design.get("nodes", {})
    cells = {**outputs, **nodes}
    # Foldback publishers: each is one wide AND published on a macrocell's PT1
    # (``pt1_mux=flb``) and read by any product term in its block as a single
    # literal — the fabric's only logic-SHARING mechanism (test/test_foldback_writer.py).
    # Readers reference a publisher by its name as a literal ``(fb, 'P')``; that
    # literal takes no UIM switch (it reads the block-local ``MC<n>_FLB`` column),
    # so it is skipped in routing and instead constrains the publisher and every
    # reader into one block.
    foldbacks = design.get("foldbacks", {})
    fb_names = set(foldbacks)

    # Resolve input pins -> pads (sources). Inputs are pinned.
    in_pad = {}
    for sig, spec in design["inputs"].items():
        if spec.get("pin") is None:
            raise NotImplementedError("free input placement is out of scope")
        in_pad[sig] = _pad_of_pin(dev, spec["pin"])

    def concrete_source(sig, place):
        """Source a literal routes from, given a concrete placement: an input
        pad, an output read back through its own pad, or a buried node read back
        through its macrocell feedback ``MC<n>_FB``."""
        if sig in in_pad:
            return in_pad[sig] + "_PAD"
        if sig in outputs:
            return dev._d["macrocells"][place[sig]]["pad"] + "_PAD"
        if sig in nodes:
            return place[sig] + "_FB"
        raise PlaceRouteUnsat(f"literal {sig} is neither input, output, nor node")

    def cell_sigs(spec):
        """The signals a cell reads through a UIM switch: its cover, its output
        enable and its PT4/PT5 side terms. A foldback column takes no switch.
        Routing and the Hall cuts both read this one definition, so a cut can
        never name a reader that does not really demand the source."""
        sigs = {sig for term in spec["cover"] for sig, _pol in term}
        sigs |= {sig for sig, _pol in spec.get("oe") or []}
        reg = spec.get("registered") or {}
        for key in ("async_set", "ptclk"):
            if reg.get(key):
                sigs.add(reg[key]["sig"])
        if reg.get("ce"):
            sigs |= {sig for sig, _pol in reg["ce"]["term"]}
        return sigs - fb_names

    def cell_sources(spec, place):
        return {concrete_source(sig, place) for sig in cell_sigs(spec)}

    def fb_sources(term, place):
        """UIM sources a publisher's own wide AND needs (routed in its block)."""
        # A foldback literal costs no UIM switch -- it is read off the block-local
        # `MC<n>_FLB` column, exactly as in `cell_sources` above. A publisher's
        # own PT1 is just another product term, so the same rule applies to it.
        # Without it, a column whose cube reads another column reaches
        # `concrete_source` and dies with "literal fb$0 is neither input, output,
        # nor node". Skipping it is only safe TOGETHER with the readers_of coupling just below, which keeps
        # the nesting publisher in the inner column's block -- without that, the
        # inner column can be placed where the outer cannot see it and the
        # bitstream is wrong on silicon while readback `verify` passes.
        return {concrete_source(sig, place) for sig, _pol in term
                if sig not in fb_names}

    # Which cells read each foldback (couples the publisher into their block).
    readers_of = {fb: set() for fb in foldbacks}
    for name, spec in cells.items():
        lits = {s for term in spec["cover"] for s, _ in term}
        lits |= {s for s, _ in spec.get("oe") or []}
        # PT4/PT5 side terms read the array like any other product term, so a
        # column literal there couples the reader's block exactly like one in
        # the cover (pack's withdrawal can now put one in a clock enable).
        reg = spec.get("registered") or {}
        if reg.get("ce"):
            lits |= {s for s, _ in reg["ce"]["term"]}
        if reg.get("ptclk"):
            lits.add(reg["ptclk"]["sig"])
        if reg.get("async_set"):
            lits.add(reg["async_set"]["sig"])
        for fb in sorted(lits & fb_names):   # sorted(): determinism
            readers_of[fb].add(name)
    # A publisher whose own cube reads another column is a READER of it, and the
    # FLB column is block-local, so it must share that column's block. Without
    # this the pair can be placed apart and the outer publisher reads a column
    # that does not reach it.
    for outer, spec in foldbacks.items():
        for fb in sorted({s for s, _p in spec["term"]} & fb_names):
            if fb != outer:
                readers_of[fb].add(outer)

    # How many cascade expanders each cell needs. A cell whose cover fits its own
    # sum needs none (the overwhelmingly common case, and no extra constraints).
    n_exp = {name: _expanders_needed(len(spec["cover"]), _own_capacity(spec))
             for name, spec in cells.items()}
    for name, k in n_exp.items():
        # A chain can be at most 15 expanders (block offset), so this is the one
        # genuinely unsatisfiable width — report it as such rather than as UNSAT.
        if k > BLOCK_SIZE - 1:
            raise PlaceRouteUnsat(
                f"{name} needs {len(cells[name]['cover'])} product terms = "
                f"{k} cascade expanders, more than a block can chain "
                f"({BLOCK_SIZE - 1})")

    # Cheap resource pre-check. Every cell costs one macrocell plus one per cascade
    # expander, so if the total exceeds the device there is no point handing z3 an
    # instance it can only refute — and "93 macrocells needed, 64 available, here
    # are the hogs" is an actionable answer where a bare UNSAT is not.
    # Foldback publishers are free when an existing cell has a spare PT1 to carry
    # them; only the surplus needs a macrocell of its own.
    hostable = [n for n, spec in cells.items() if can_host_foldback(spec)]
    dedicated_fbs = max(0, len(foldbacks) - len(hostable))
    demand = len(cells) + sum(n_exp.values()) + dedicated_fbs
    if demand > len(mc_list):
        worst = sorted(((k, len(cells[k]["cover"])) for k in n_exp if n_exp[k]),
                       key=lambda kv: -kv[1])[:5]
        raise PlaceRouteUnsat(
            f"design needs {demand} macrocells ({len(cells)} cells + "
            f"{sum(n_exp.values())} cascade expanders + {dedicated_fbs} dedicated "
            f"foldback publishers; {len(foldbacks) - dedicated_fbs} of "
            f"{len(foldbacks)} publishers ride along on a spare PT1) but only "
            f"{len(mc_list)} are available. Widest cones: "
            + ", ".join(f"{k} ({w} product terms)" for k, w in worst))

    # Pads the design itself occupies: every input pin, plus every pin an output is
    # pinned to. A free-placed output can land on any drivable pad, so those stay
    # available to nodes too — the at-most-one-cell-per-macrocell rule keeps them
    # apart.
    used_pads = set(in_pad.values())
    used_pads |= {_pad_of_pin(dev, spec["pin"]) for spec in outputs.values()
                  if spec.get("pin") is not None}
    out_pads = {_pad_of_pin(dev, spec["pin"]) for spec in outputs.values()
                if spec.get("pin") is not None}
    buried_mcs = _buried_macrocells(dev, used_pads, out_pads)
    # Invisible macrocells: the 32 with no package pin, plus the four JTAG-pad
    # cells (their driver is forced off, so they expose nothing either).
    unbonded = {m for m in _placeable_macrocells(dev)
                if dev._d["macrocells"][m].get("pad") not in dev.pinmap}
    unbonded |= _jtag_macrocells(dev)

    # -- legal domains, computed BEFORE the variables -------------------------
    #
    # Each placed entity may only sit on certain macrocells. Under the integer
    # encoding that was a big `Or` of equalities handed to the solver; one-hot
    # simply never creates the illegal variables, which is most of why it
    # propagates better. Both encodings read the domains from here.
    input_pad_mcs = {m for m, mc in dev._d["macrocells"].items()
                     if mc.get("pad") in set(in_pad.values())}
    placeable = set(mc_list)

    def chain_ok(mc, k):
        """Can a cell at ``mc`` own k expanders below it?"""
        if not _chain_fits_block(mc, k):
            return False
        return all(e in placeable and e not in input_pad_mcs
                   for e in _chain_mcs(mc, k))

    blocks_of_dev = sorted(set(block_of.values()))
    dom = {}
    for o, spec in outputs.items():
        if spec.get("pin") is not None:
            pad = _pad_of_pin(dev, spec["pin"])
            mc = next((m for m, p in io_mcs.items() if p == pad), None)
            if mc is None:
                raise PlaceRouteUnsat(f"output {o}: pin {spec['pin']} is not a "
                                      f"drivable I/O pad")
            dom[o] = [mc]
        else:                                             # free: any drivable pin
            dom[o] = [m for m in mc_list if m in io_mcs]
    for nname, spec in nodes.items():
        forced_mc = _pin_node_for(nname, nodes)
        dom[nname] = ([spec["mc"]] if spec.get("mc") is not None
                      else [forced_mc] if forced_mc
                      else [m for m in mc_list if m in buried_mcs])
    # A cell carrying a GOE-borne output enable can only sit where a global net
    # can READ it: the 23 macrocells named by some `globals.GOEn.mux`. They span
    # all four blocks, so this narrows placement without forcing a block. An
    # enable that is a package pin is not placed at all and is checked later,
    # against that pin's pad.
    goe_users = _goe_enables(design)
    goe_fb_mcs = goe.fb_macrocells(dev)
    for sig in goe_users:
        if sig in in_pad:
            if not goe.pad_nets(dev, in_pad[sig] + "_PAD"):
                raise PlaceRouteUnsat(
                    f"output enable {sig} is on pin pad {in_pad[sig]}, which no "
                    f"GOE net can read. Nets read: "
                    + ", ".join(sorted(
                        p for n in goe.NETS for p in goe.sources(dev, n)[0])))
            continue
        if sig not in dom:
            raise PlaceRouteUnsat(f"output enable {sig} is neither a pin nor a "
                                  f"placed cell")
        legal = [m for m in dom[sig] if m in goe_fb_mcs]
        if not legal:
            raise PlaceRouteUnsat(
                f"output enable {sig} must sit on a macrocell some GOE net can "
                f"read, and its {len(dom[sig])} candidate(s) include none. "
                f"Readable: {', '.join(sorted(goe_fb_mcs, key=_mc_num))}")
        dom[sig] = legal

    for name, k in n_exp.items():                         # cascade chain room
        if k:
            legal = [m for m in dom.get(name, mc_list) if chain_ok(m, k)]
            if not legal:
                raise PlaceRouteUnsat(
                    f"{name} needs {k} cascade expander(s); no macrocell has that "
                    f"many free neighbours below it within its block")
            dom[name] = legal
    for name in cells:
        if not dom.get(name):
            raise PlaceRouteUnsat(f"{name}: no legal macrocell")

    # CATEGORICAL capacity check. `pack._mc_demand` counts macrocells as if they
    # were fungible -- 61 cells + 1 expander = 62 of 64, "it fits". They are NOT
    # fungible: a buried node may only take a BURIED cell (see `_buried_macrocells`
    # for which those are -- cells behind input pads included). Without this
    # check, a design needing more buried cells than there are leaves the whole
    # placement search refuting an infeasible instance, for hours.
    # Hall's condition over every subset is the general test; the two that bite in
    # practice are checked here, and both name the shortfall.
    need_buried = [n for n in cells if all(m in buried_mcs for m in dom[n])]
    if len(need_buried) > len(buried_mcs):
        raise PlaceRouteUnsat(
            f"{len(need_buried)} cells can only be placed on buried macrocells "
            f"but the device has {len(buried_mcs)} (of {len(mc_list)} placeable; "
            f"{len(set(in_pad.values()))} pads are design inputs and "
            f"{sum(1 for sp in outputs.values() if sp.get('pin') is not None)} "
            f"are pinned outputs). Shortfall {len(need_buried) - len(buried_mcs)}: "
            f"the design must share more logic (foldback publishers) or use "
            f"fewer buried nodes.")
    for b in blocks_of_dev:
        forced = [n for n in cells if {block_of[m] for m in dom[n]} == {b}]
        room = sum(1 for m in mc_list if block_of[m] == b)
        if len(forced) > room:
            raise PlaceRouteUnsat(
                f"block {b}: {len(forced)} cells are forced into it (by pin) but "
                f"it has only {room} macrocells")

    s = _WhySolver()
    # Foldback publishers may ride on a host cell or take a buried macrocell of
    # their own, so their domain is the union of both possibilities.
    for fb, spec in foldbacks.items():
        dom[fb] = ([spec["mc"]] if spec.get("mc") is not None
                   else sorted({m for m in mc_list
                                if m in buried_mcs
                                or any(m in dom[c] for c in hostable)},
                               key=lambda m: int(m[2:])))
        if not dom[fb]:
            raise PlaceRouteUnsat(f"foldback {fb}: no legal macrocell")

    # A column that cannot reach one of its readers, named rather than
    # left for z3 to refute. The constructive placer copies a column into each
    # block that reads it, so the coupling it checks does not apply there.
    if not _CONSTRUCTIVE:
        why = _block_coupling_conflict(cells, foldbacks, readers_of, dom, block_of)
        if why:
            raise PlaceRouteUnsat(why)

    def why_dom(n):
        spec = cells.get(n) or foldbacks.get(n) or {}
        who = f"publisher {n}" if n in foldbacks else n
        d = dom[n]
        if len(d) == 1:
            by = "its pin" if spec.get("pin") is not None else "the design"
            return f"{who} is fixed to {d[0]} by {by}"
        span = ", ".join(d) if len(d) <= 6 else f"{d[0]} ... {d[-1]}"
        return f"{who} can only go on one of {len(d)} macrocells ({span})"

    P = (_OneHotPlacement if _ONEHOT else _IntPlacement)(s, dom, mc_list, why_dom)
    _log(f"placement encoding: {P.kind}")
    blocks = sorted(set(block_of.values()))

    def in_block(name, blk):
        return P.in_block(name, blk, block_of)

    # Spare bonded pads are a fallback, not a first choice: a node placed there
    # drives a pin the design never asked about. `prefer_unbonded` is an
    # assumption, so it is dropped (and only then) if nothing else fits.
    prefer_unbonded = z3.Bool("prefer_unbonded")
    for nname, spec in nodes.items():
        if spec.get("mc") is None:
            pref = [P.eq(nname, m) for m in dom[nname] if m in unbonded]
            s.add(z3.Implies(prefer_unbonded,
                             z3.Or(pref) if pref else z3.BoolVal(False)))

    for fb, spec in foldbacks.items():
        if spec.get("mc") is None:
            # DUAL-PURPOSE: ride along on a cell that has a spare PT1 (costs no
            # macrocell), or DEDICATED: own a buried macrocell, distinct from
            # every cell. Nothing in between — landing on a cell that has no room
            # would silently steal a product term from its sum.
            share = z3.Or([P.same(fb, c) for c in hostable])
            ded_where = [P.eq(fb, m) for m in dom[fb] if m in buried_mcs]
            dedicated = z3.And(z3.Or(ded_where) if ded_where else z3.BoolVal(False),
                               *[z3.Not(P.same(fb, c)) for c in cells])
            s.add(z3.Or(share, dedicated) if hostable else dedicated,
                  why=f"publisher {fb} needs a PT1: a spare one on a cell, or a "
                      f"buried macrocell of its own")
        # publisher and each reader share one block (foldback is block-local).
        for r in sorted(readers_of[fb]):   # sorted(): determinism
            s.add(z3.Or([z3.And(in_block(fb, b), in_block(r, b))
                         for b in blocks]),
                  why=f"publisher {fb} and its reader {r} share a block (the "
                      f"column is block-local)")

    # Cells are pairwise distinct, and so are publishers (a macrocell has ONE PT1,
    # so two publishers can never share one) — but a publisher and its host cell
    # are deliberately the same macrocell, so the two sets are not joint-distinct.
    P.distinct(list(cells), "cell")
    if len(foldbacks) > 1:
        P.distinct(list(foldbacks), "publisher (it has one PT1)")

    # DETECT falling-edge shift chains and warn. Nothing here steers placement:
    # splitting the two stages across blocks measured WORSE (see
    # `negedge_chain_pairs`).
    negedge_pairs = negedge_chain_pairs(cells, fb_names)
    if negedge_pairs:
        _log(f"negedge shift chain(s): {len(negedge_pairs)} producer->consumer "
             f"pair(s) -- known hold hazard, rate is placement-dependent")

    # `Or(share, dedicated)` above lets z3 pick either, and it has no reason to
    # prefer the cheap one — so ask for it. `pack._mc_demand` optimizes against the
    # assumption that only the surplus publishers cost a macrocell, and this is
    # what makes the placer actually deliver that. Soft: if block-locality makes
    # sharing impossible, the assumption is dropped and the design simply uses
    # more macrocells (see the assumption ladder in the CEGAR loop below).
    prefer_shared = z3.Bool("prefer_shared_foldbacks")
    free_fbs = [fb for fb, spec in foldbacks.items() if spec.get("mc") is None]
    if free_fbs:
        ded_flags = []
        for fb in free_fbs:
            flag = z3.Bool(f"fb_dedicated_{fb}")
            s.add(flag == z3.And(*[z3.Not(P.same(fb, c)) for c in cells])
                  if cells else flag)
            ded_flags.append(flag)
        s.add(z3.Implies(prefer_shared,
                         z3.AtMost(*ded_flags, max(0, len(free_fbs) - len(hostable)))))

    # -- per-block fan-in ----------------------------------------------------
    #
    # A block presents its product terms with 40 UIM switches, each a 10:1 mux
    # selecting ONE source, so routing a block is a bipartite matching and a block
    # can never carry more than 40 distinct sources. The CEGAR loop below already
    # discovers that — by proposing a placement, failing to route it, and
    # excluding it. That is fine on a half-empty part and hopeless on a full one:
    # with blocks at 16/16 macrocells and 30-34 of 40 fan-in, almost every
    # placement is infeasible and each refutation removes a single point of a
    # combinatorial space.
    #
    # So state the constraint instead of discovering it. Every signal resolves to
    # exactly one source (an input's pad, an output's own pad, a node's own
    # `MC<n>_FB`) wherever it is placed, so the number of distinct SOURCES a block
    # needs equals the number of distinct SIGNALS its cells read. That count is
    # placement-independent and bounds cleanly. Foldback reads are excluded — they
    # take the block-local FLB column, not a switch.
    #
    # This is a *relaxation*: it is necessary but not sufficient (it counts
    # sources without checking the matching), so it never excludes a placement
    # that would have routed. The router still has the final say.
    readers_of_sig = {}                       # signal -> {cell or publisher name}
    for name, spec in cells.items():
        sigs = {s for term in spec["cover"] for s, _ in term}
        sigs |= {s for s, _ in spec.get("oe") or []}
        reg = spec.get("registered") or {}
        if reg.get("async_set"):
            sigs.add(reg["async_set"]["sig"])
        if reg.get("ptclk"):
            sigs.add(reg["ptclk"]["sig"])
        if reg.get("ce"):
            sigs |= {s for s, _ in reg["ce"]["term"]}
        # sorted(): this set's iteration order is Python-hash dependent, and it
        # decides the INSERTION order of readers_of_sig, which in turn decides
        # the order the per-block fan-in constraints are asserted below. Same
        # formula, different term order, different (equally valid) model -- i.e.
        # a different bitstream from identical input.
        for sig in sorted(sigs - fb_names):
            readers_of_sig.setdefault(sig, set()).add(name)
    for fb, spec in foldbacks.items():        # a publisher's own AND routes too
        for sig, _pol in spec["term"]:
            if sig not in fb_names:
                readers_of_sig.setdefault(sig, set()).add(fb)

    for b in blocks:
        n_switches = len(dev._d["blocks"][b]["switches"])
        here = []
        for sig, users in sorted(readers_of_sig.items()):
            flag = z3.Bool(f"fanin_{b}_{sig}")
            s.add(flag == z3.Or([in_block(u, b) for u in sorted(users)]))
            here.append(flag)
        if len(here) > n_switches:
            s.add(z3.AtMost(*here, n_switches),
                  why=f"block {b} can read at most {n_switches} distinct signals")

    # -- cascade constraints -------------------------------------------------
    # Step 1 (restricting a cell to macrocells that can host its chain) is already
    # folded into `dom` above, so only the exclusions remain.
    for name, k in n_exp.items():
        if not k:
            continue
        # the expanders occupy whole macrocells — keep every other cell off them.
        for m in dom[name]:
            taken = _chain_mcs(m, k)
            for other in cells:
                if other == name:
                    continue
                blocked = [z3.Not(P.eq(other, t)) for t in taken if t in dom[other]]
                if blocked:
                    s.add(z3.Implies(P.eq(name, m), z3.And(blocked)),
                          why=f"{name} on {m} puts its {k} cascade expander(s) "
                              f"on {', '.join(taken)}, where no other cell may sit")
    # 3. two chains must not overlap each other.
    for a, ka in n_exp.items():
        for b, kb in n_exp.items():
            if a >= b or not ka or not kb:
                continue
            for ma in dom[a]:
                for mb in dom[b]:
                    if set(_chain_mcs(ma, ka)) & set(_chain_mcs(mb, kb)):
                        s.add(z3.Not(z3.And(P.eq(a, ma), P.eq(b, mb))),
                              why=f"{a} on {ma} and {b} on {mb} would need "
                                  f"overlapping cascade chains")

    # Block-level warm start (see `_BlockHinter`): pick which block each cell
    # lands in with a 4-valued relaxation that solves in milliseconds, then let
    # the real model fill in macrocells under that hint.
    pinned_block = {o: block_of[_mc_of_pad(dev, io_mcs, _pad_of_pin(dev, spec["pin"]))]
                    for o, spec in outputs.items() if spec.get("pin") is not None}
    hinter = _BlockHinter(dev, cells, foldbacks, blocks,
                          {b: sum(1 for m in mc_list if block_of[m] == b)
                           for b in blocks},
                          pinned_block, readers_of_sig, n_exp, hostable,
                          min(len(dev._d["blocks"][b]["switches"]) for b in blocks))
    hint, hint_lit, hint_n = None, None, 0
    rounds = 0

    # Who reads each signal through a switch, for the Hall cuts (`hall_cut`).
    sig_readers = {}
    for name, spec in cells.items():
        for sig in cell_sigs(spec):
            sig_readers.setdefault(sig, set()).add(name)
    for fb, spec in foldbacks.items():
        for sig, _pol in spec["term"]:
            if sig not in fb_names:
                sig_readers.setdefault(sig, set()).add(fb)

    def hall_cut(b, hall, place):
        """z3: every source in ``hall`` is demanded in block ``b`` -- a reader of
        some signal sits in ``b``, and that signal is placed where it yields the
        source. Any placement where this holds cannot route ``b``: more sources
        than switches able to carry them, whatever else is there. So
        the cut takes the whole family, where a point cut took one placement.
        None if a source cannot be traced to a signal; the caller then cuts the
        point, which is always sound."""
        conj = []
        for src in sorted(hall):
            alts = []
            for sig in sorted(sig_readers):
                if concrete_source(sig, place) != src:
                    continue
                there = z3.Or([in_block(r, b) for r in sorted(sig_readers[sig])])
                alts.append(there if sig in in_pad
                            else z3.And(P.eq(sig, place[sig]), there))
            if not alts:
                return None
            conj.append(z3.Or(alts))
        return z3.And(conj)
    refuted = {}                   # block -> placements routing refuted there
    _log(f"model built: {len(cells)} cells, {len(foldbacks)} foldbacks, "
         f"{len(mc_list)} macrocells, {sum(n_exp.values())} expanders")

    # -- constructive placement ------------------------------------------------
    #
    # Asking z3 to DECIDE this placement is undecidable at `tests/spichip` scale
    # (`unknown` at 600 s under both encodings, with and without the hint layer,
    # with and without the forced pinout). So construct one.
    #
    # The binding resource is per-block fan-in: a block routes its product terms
    # through 40 UIM switches, each selecting ONE source, so a block can carry at
    # most 40 distinct SIGNALS. Everything below optimizes that directly.
    #
    #   A. GROUP   cells that must share a block (a foldback publisher and every
    #              reader of it -- the FLB column is block-local).
    #   B. PACK    groups into blocks, heaviest first, each into the block whose
    #              signal set it overlaps most (fewest NEW sources), subject to
    #              macrocell capacity and the 40-source limit.
    #   C. FILL    macrocells within a block: cascade chains first (they need
    #              consecutive cells), then pinned, then the rest.
    #   D. ROUTE   each block with the exact bipartite matcher; on failure,
    #              evict the group contributing the most sources to the failing
    #              block and retry.
    #
    # Randomized tie-breaks + restarts, because a greedy pass is cheap and the
    # failure mode of greedy is a bad early commitment, not a slow search.
    def _reserve(g, b, freeset, hosted):
        """Reserve real macrocells in block `b` for every member of group `g`.

        Returns (assignment, used, newly_hosted) or None. This is where the first
        version was wrong: packing counted macrocells as a scalar, but domains are
        CATEGORICAL -- an output may only take an I/O cell (7 per block), a node
        only a buried one -- so a block could pass a count check and still have
        nowhere legal to put the cells. Reserving for real makes capacity exact.
        """
        assign, used, newly = {}, set(), set()
        # cascade chains first: they need k consecutive free cells below them.
        for n in sorted((x for x in g if x in cells), key=lambda x: -n_exp.get(x, 0)):
            k = n_exp.get(n, 0)
            cands = [m for m in dom[n]
                     if block_of[m] == b and m in freeset and m not in used
                     and all(e in freeset and e not in used for e in _chain_mcs(m, k))]
            if not cands:
                return None
            cands.sort(key=lambda m: (0 if (n in nodes and m in unbonded) else 1,
                                      int(m[2:])))
            assign[n] = cands[0]
            used.add(cands[0])
            used.update(_chain_mcs(cands[0], k))
        # Publisher copies are installed per block by `_install_cols` after
        # packing (columns are replicated, not grouped), so a group carries
        # cells only.
        return assign, used, newly

    _placed = {}

    def _placed_hostable(b, hosted):
        return [(c, m) for c, m in _placed.items()
                if c in hostable and block_of[m] == b and m not in hosted]

    def _constructive():
        n_switch = {b: len(dev._d["blocks"][b]["switches"]) for b in blocks}
        names = list(cells)

        sig_of = {}
        for name, spec in cells.items():
            sg = {x for term in spec["cover"] for x, _ in term}
            sg |= {x for x, _ in spec.get("oe") or []}
            reg = spec.get("registered") or {}
            if reg.get("async_set"):
                sg.add(reg["async_set"]["sig"])
            if reg.get("ptclk"):
                sg.add(reg["ptclk"]["sig"])
            if reg.get("ce"):
                sg |= {s for s, _ in reg["ce"]["term"]}
            sig_of[name] = sg - fb_names
        for fb, spec in foldbacks.items():
            sig_of[fb] = {x for x, _ in spec["term"] if x not in fb_names}

        # Columns are REPLICATED, not grouped: a copy is installed in every
        # block that reads one (`FB_2_<col>`, `FB_3_<col>`). A group therefore
        # carries cells only;
        # the columns its members read become per-block obligations planned
        # by `_install_cols` after packing. This is what lets readers pinned into
        # different blocks (`tests/spichip`'s D bus) share a published cube at all.
        fb_reads_of_cell = {}
        for name, spec in cells.items():
            lits = {x for term in spec["cover"] for x, _ in term}
            lits |= {x for x, _ in spec.get("oe") or []}
            reg = spec.get("registered") or {}
            if reg.get("ce"):
                lits |= {x for x, _ in reg["ce"]["term"]}
            if reg.get("ptclk"):
                lits.add(reg["ptclk"]["sig"])
            if reg.get("async_set"):
                lits.add(reg["async_set"]["sig"])
            fb_reads_of_cell[name] = lits & fb_names
        fb_deps = {fb: {x for x, _ in spec["term"] if x in fb_names}
                   for fb, spec in foldbacks.items()}

        def col_closure(cols):
            """`cols` plus every column their cubes read, transitively — a
            nested publisher must sit in the same block as the column it
            reads, so installing one installs its dependencies too."""
            out, todo = set(), list(cols)
            while todo:
                c = todo.pop()
                if c not in out:
                    out.add(c)
                    todo.extend(fb_deps[c])
            return out

        def _install_cols(cols_needed, b, free_b, hosted):
            """Plan one publisher copy per column in `cols_needed` for block
            `b`: ride the spare PT1 of a hostable cell already placed there
            (a pad cell can host a column), or
            take a free buried macrocell. Runs AFTER cell packing, so every
            potential host is known. Mutates nothing; returns
            (assign {(col, b): mc}, rides, dedicated) or None."""
            assign, rides, ded = {}, set(), set()
            for c in cols_needed:
                host = next((m for _cell, m in
                             _placed_hostable(b, hosted | rides)), None)
                if host is not None:
                    assign[(c, b)] = host
                    rides.add(host)
                    continue
                cands = sorted((m for m in free_b
                                if m in buried_mcs and m not in ded),
                               key=lambda m: int(m[2:]))
                if not cands:
                    return None
                assign[(c, b)] = cands[0]
                ded.add(cands[0])
            return assign, rides, ded

        # SOFT grouping: readers of a column pack together whenever their
        # pinned blocks allow it (then one copy serves them all); a column
        # whose readers cannot legally share a block — `tests/spichip`'s D bus
        # spans two blocks by its forced pinout — is left ungrouped and
        # replication serves it. Without any cohesion every reader scatters and
        # each block it lands in demands a copy, which exhausts the part.
        parent = {n: n for n in names}
        allow = {n: {block_of[m] for m in dom[n]} for n in names}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def try_union(a, b):
            ra, rb = find(a), find(b)
            if ra == rb:
                return
            merged = allow[ra] & allow[rb]
            if merged:
                parent[ra] = rb
                allow[rb] = merged

        for fb in sorted(foldbacks):
            rs = sorted(r for r in readers_of[fb] if r in cells)
            for a, b_ in zip(rs, rs[1:]):
                try_union(a, b_)

        groups = {}
        for n in names:
            groups.setdefault(find(n), []).append(n)
        glist = list(groups.values())

        def allowed_blocks(g):
            ok = set(blocks)
            for n in g:
                ok &= {block_of[m] for m in dom[n]}
            return ok

        _why = {}
        for attempt in range(_GREEDY_RESTARTS):
            rng = random.Random(attempt)
            affinity_first = (attempt % 2 == 0)
            free = {b: {m for m in mc_list if block_of[m] == b} for b in blocks}
            bsig = {b: set() for b in blocks}
            place, hosted = {}, set()
            fbplace = {}                       # (column, block) -> publisher MC
            demand_cols = {b: set() for b in blocks}  # columns per block
            _placed.clear()
            gblock = {}
            # MOST-CONSTRAINED FIRST: sorting by cone size alone puts pinned
            # outputs (exactly one legal block each) last, by which point the free
            # cells have eaten that block's 40 sources.
            order = sorted(glist, key=lambda g: (len(allowed_blocks(g)),
                                                 -len(set().union(*(sig_of[n] for n in g))),
                                                 rng.random()))
            ok = True
            for g in order:
                gs = set().union(*(sig_of[n] for n in g))
                need = col_closure(set().union(*(fb_reads_of_cell[n]
                                                 for n in g)))
                best = None
                for b in allowed_blocks(g):
                    newcols = sorted(need - demand_cols[b])
                    csrc = (set().union(*(sig_of[c] for c in newcols))
                            if newcols else set())
                    if len(bsig[b] | gs | csrc) > n_switch[b]:
                        continue
                    trial = _reserve(g, b, free[b], hosted)
                    if trial is None:
                        continue
                    # Column-HOSTING capacity, checked here because install
                    # runs later and cannot undo a commitment. Every copy in
                    # this block needs its own PT1: either a placed hostable
                    # cell or a free buried macrocell of its own. Optimistic
                    # bound — a still-free macrocell might yet hold a hostable
                    # cell OR serve as a dedicated publisher, so count it once.
                    # Without it a block can accumulate more columns than hosts,
                    # and every restart dies at install.
                    would = len(demand_cols[b] | set(newcols))
                    placed_hosts = len(_placed_hostable(b, hosted))
                    n_group_hosts = sum(1 for x in trial[0] if x in hostable)
                    if would > (placed_hosts + n_group_hosts
                                + len(free[b] - trial[1])):
                        continue
                    # At 97% occupancy packing purely by
                    # source affinity STRANDS capacity -- a later buried node
                    # finds no legal cell in any block. Half the restarts
                    # therefore pack by remaining capacity first and affinity
                    # second; a greedy pass is cheap, so diversify rather than
                    # guess which matters for a given design.
                    # A new copy will cost at least a PT1 here later (installs
                    # run after packing, when every host is known) — bias
                    # against scattering readers, which multiplies copies.
                    added = (len(bsig[b] | gs | csrc) - len(bsig[b])
                             + len(newcols))
                    legal_free = sum(1 for m in free[b]
                                     if any(m in dom[n] for n in g))
                    key = ((added, -legal_free, rng.random()) if affinity_first
                           else (-legal_free, added, rng.random()))
                    if best is None or key < best[0]:
                        best = (key, b, trial, newcols, csrc)
                if best is None:
                    ok = False
                    _why["pack"] = _why.get("pack", 0) + 1
                    if attempt == 0:                       # diagnose the first miss
                        why_b = []
                        for b in sorted(allowed_blocks(g)):
                            newcols = sorted(need - demand_cols[b])
                            csrc = (set().union(*(sig_of[c] for c in newcols))
                                    if newcols else set())
                            if len(bsig[b] | gs | csrc) > n_switch[b]:
                                why_b.append(f"{b}:fanin({len(bsig[b] | gs | csrc)}"
                                             f">{n_switch[b]})")
                            elif _reserve(g, b, free[b], hosted) is None:
                                why_b.append(f"{b}:nocell(free={len(free[b])})")
                            else:
                                why_b.append(f"{b}:?")
                        _log(f"constructive: STUCK on group {g[:3]}"
                             f"{'...' if len(g) > 3 else ''} "
                             f"({len(g)} members, {len(gs)} signals); "
                             f"blocks {' '.join(why_b) or 'NONE ALLOWED'}")
                    break
                _, b, (assign, used, newly), newcols, csrc = best
                for n, m in assign.items():
                    place[n] = m
                    gblock[n] = b
                    _placed[n] = m
                demand_cols[b] |= set(newcols)
                free[b] -= used
                hosted |= newly
                bsig[b] |= gs | csrc
            if not ok:
                continue

            # -- install the publisher copies each block demands ---------------
            # Runs AFTER cell packing, so every potential host (a placed cell
            # with a spare PT1) is known: copies ride wherever possible and
            # take a free buried macrocell only when no host remains. Repairs
            # re-run it from the post-packing state, which is what `free` holds
            # at this point (`_reserve` never hosts).
            free_pack = {b: set(free[b]) for b in blocks}

            def install_all(freestate):
                """Install every block's demanded columns. Returns
                (fbplace, free_after, hosted_after) or None."""
                fb_out, fr = {}, {b: set(freestate[b]) for b in blocks}
                hosted_out = set()
                for b in blocks:
                    todo = sorted(demand_cols[b],
                                  key=lambda c: (len(col_closure({c})), c))
                    got = _install_cols(todo, b, fr[b], hosted_out)
                    if got is None:
                        if attempt == 0:
                            nbf = sum(1 for m in fr[b] if m in buried_mcs)
                            _log(f"constructive: INSTALL failed in {b}: "
                                 f"{len(todo)} columns {todo}, hosts="
                                 f"{len(_placed_hostable(b, hosted_out))}, "
                                 f"buried free={nbf}")
                        return None
                    assign, rides, ded = got
                    fb_out.update(assign)
                    hosted_out |= rides
                    fr[b] -= ded
                return fb_out, fr, hosted_out

            got = install_all(free_pack)
            if got is None:
                _why["cols"] = _why.get("cols", 0) + 1
                continue
            fbplace, free, hosted = got

            for _repair in range(8):
                bad = _route_check(place, fbplace)
                if bad is None:
                    _log(f"constructive: placed on attempt {attempt + 1} "
                         f"(repairs: {_repair})")
                    return place, fbplace
                _why["route"] = _why.get("route", 0) + 1
                if attempt == 0 and _repair == 0:
                    srcs = set()
                    for nm, sp in cells.items():
                        if block_of[place[nm]] == bad:
                            srcs |= cell_sources(sp, place)
                    ncopy = 0
                    for (f, bb) in fbplace:
                        if bb == bad:
                            ncopy += 1
                            srcs |= fb_sources(foldbacks[f]["term"], place)
                    _log(f"constructive: block {bad} does not route: "
                         f"{len(srcs)} sources of {n_switch[bad]}, "
                         f"{sum(1 for n in place if block_of[place[n]] == bad)}"
                         f" cells + {ncopy} column copies")
                # evict the group contributing most sources to the failing block
                here = [g for g in glist if gblock.get(g[0]) == bad]
                if len(here) < 2:
                    break
                worst = max(here, key=lambda g: len(set().union(*(sig_of[n] for n in g))))
                wgs = set().union(*(sig_of[n] for n in worst))
                wneed = col_closure(set().union(*(fb_reads_of_cell[n]
                                                  for n in worst)))
                alts = [b for b in allowed_blocks(worst) if b != bad]
                moved = False
                for nb in sorted(alts, key=lambda _: rng.random()):
                    wnew = wneed - demand_cols[nb]
                    wsrc = (set().union(*(sig_of[c] for c in wnew))
                            if wnew else set())
                    if len(bsig[nb] | wgs | wsrc) > n_switch[nb]:
                        continue
                    for n in worst:
                        free_pack[bad].add(place[n])
                    trial = _reserve(worst, nb, free_pack[nb], hosted)
                    if trial is None:
                        for n in worst:
                            free_pack[bad].discard(place[n])
                        continue
                    assign, used, _newly = trial
                    saved = {n: place[n] for n in assign}
                    for n, m in assign.items():
                        place[n] = m
                        gblock[n] = nb
                        _placed[n] = m
                    free_pack[nb] -= used
                    demand_cols[nb] |= wnew
                    got = install_all(free_pack)
                    if got is None:                 # columns no longer install
                        for n, m in saved.items():  # undo the move
                            place[n] = m
                            gblock[n] = bad
                            _placed[n] = m
                        free_pack[nb] |= used
                        demand_cols[nb] -= wnew
                        for n in worst:
                            free_pack[bad].discard(place[n])
                        continue
                    fbplace, free, hosted = got
                    bsig[nb] |= wgs | wsrc
                    moved = True
                    break
                if not moved:
                    break
        _log(f"constructive: all {_GREEDY_RESTARTS} restarts failed; causes={_why}")
        return None

    def _route_check(place, fbplace):
        """None if every block routes, else the name of the first block that does not."""
        per_block = {}
        for name, spec in cells.items():
            per_block.setdefault(block_of[place[name]], set()).update(
                cell_sources(spec, place))
        for (fb, b), _mc in fbplace.items():   # one entry per publisher copy
            per_block.setdefault(b, set()).update(
                fb_sources(foldbacks[fb]["term"], place))
        for b, srcs in per_block.items():
            try:
                router.route(dev, b, srcs)
            except router.RouteError:
                return b
        return None

    if _CONSTRUCTIVE:
        t = time.time()
        got = _constructive()
        _log(f"constructive placement: "
             f"{'OK' if got else 'FAILED'} in {time.time() - t:.1f}s")
        if got is None:
            raise PlaceRouteUnsat(
                "constructive placer found no routable placement "
                f"in {_GREEDY_RESTARTS} restarts")
        warn_negedge_chain(got[0], negedge_pairs, block_of)
        return _to_logic_placement(dev, design, got[0], got[1], in_pad)

    # CEGAR: solve placement, verify routing per block, exclude bad placements.
    # `assume` is a preference ladder, dropped one at a time from the end: first
    # sharing foldback publishers onto spare product terms, then keeping off spare
    # bonded pads. Both are preferences, not correctness constraints.
    if _TIMEOUT:
        s.set("timeout", _TIMEOUT * 1000)
        _log(f"per-call solver timeout: {_TIMEOUT}s")
    assume = [prefer_unbonded, prefer_shared]
    if _RELAX:
        assume = assume[:-_RELAX] if _RELAX < len(assume) else []
        _log(f'RELAX={_RELAX}: starting with {len(assume)} preference(s)')
    while True:
        rounds += 1
        if hint is None and _USE_HINT:
            t = time.time()
            hint = hinter.next()
            _log(f"round {rounds}: block hint #{hint_n + 1} "
                 f"{'found' if hint else 'EXHAUSTED'} in {time.time() - t:.1f}s")
            if hint is not None:
                hint_n += 1
                if _HINT_CORE:
                    # One assumption literal per cell: the unsat core can then
                    # name the conflicting cells. A single literal implying the
                    # whole conjunction (the default below) collapses the core to
                    # itself and throws that information away.
                    hint_lits = {}
                    for n, b in hint.items():
                        lit = z3.Bool(f"hb_{hint_n}_{n}")
                        s.add(z3.Implies(lit, in_block(n, b)))
                        hint_lits[lit] = n
                else:
                    hint_lit = z3.Bool(f"blockhint_{hint_n}")
                    s.add(z3.Implies(hint_lit, z3.And(
                        [in_block(n, b) for n, b in hint.items()])))
        if hint is None:
            extra = []
        elif _HINT_CORE:
            extra = list(hint_lits)
        else:
            extra = [hint_lit]
        t = time.time()
        res = s.check(*assume, *extra)
        _log(f"round {rounds}: placement solve -> {res} in {time.time() - t:.1f}s"
             f" (assumptions: {len(assume) + len(extra)})")
        if res != z3.sat:
            if hint is not None:             # this block assignment cannot extend
                culprits = None
                if _HINT_CORE:
                    core = set(s.unsat_core())
                    named = [hint_lits[l] for l in core if l in hint_lits]
                    # SOUNDNESS: only cut the subset when the core is made of
                    # hint literals ALONE. If a preference literal is in it, the
                    # conflict depends on that preference and the same cells may
                    # be placeable once it is relaxed — so fall back to the full
                    # cut, which is what the default path always does.
                    prefs = [l for l in core if l not in hint_lits]
                    if named and not prefs:
                        culprits = named
                    _log(f"round {rounds}: unsat core = {len(named)} cells"
                         f"{' + ' + str(len(prefs)) + ' preference(s)' if prefs else ''}"
                         f" of {len(hint)} -> cutting "
                         f"{len(culprits) if culprits else len(hint)}")
                hinter.exclude(hint, cells=culprits)
                hint = None
                continue
            if assume:                       # relax the weakest preference left
                assume = assume[:-1]
                continue
            if refuted:
                raise PlaceRouteUnsat(
                    f"no placement routes: UIM routing refuted "
                    f"{sum(refuted.values())} placement(s) (block "
                    + ", ".join(f"{b}: {n}" for b, n in sorted(refuted.items()))
                    + "), and the placement constraints admit no other")
            reasons = s.explain()
            raise PlaceRouteUnsat(
                "no legal placement: the placement constraints admit none at all "
                "(z3 UNSAT before any routing was tried)"
                + (". These conflict:\n" + "\n".join(f"  - {r}" for r in reasons)
                   if reasons else ""))
        model = s.model()
        place = {name: P.value(model, name) for name in cells}
        fplace = {fb: P.value(model, fb) for fb in foldbacks}

        # group sources by the block each cell lives in; route with the matcher.
        # A publisher's own wide AND routes in the publisher's block too.
        per_block = {}
        for name, spec in cells.items():
            per_block.setdefault(block_of[place[name]], set()).update(
                cell_sources(spec, place))
        for fb, spec in foldbacks.items():
            per_block.setdefault(block_of[fplace[fb]], set()).update(
                fb_sources(spec["term"], place))
        bad, hall = None, None
        for b, srcs in per_block.items():
            hall = router.hall_set(dev, b, srcs)
            if hall is not None:
                bad = b
                break
        if bad is not None:
            _log(f"round {rounds}: block {bad} does not route; adding no-good")
            refuted[bad] = refuted.get(bad, 0) + 1
            cut = None if _POINT_CUTS else hall_cut(bad, hall, place)
            if cut is None:
                # no-good: forbid this exact combination of cells+publishers in `bad`.
                here = [P.eq(name, place[name])
                        for name in cells if block_of[place[name]] == bad]
                here += [P.eq(fb, fplace[fb])
                         for fb in foldbacks if block_of[fplace[fb]] == bad]
                cut = z3.And(here)
            else:
                _log(f"round {rounds}: cutting its Hall set, {len(hall)} sources")
            s.add(z3.Not(cut))
            if hint is not None:
                # The block that failed is indicted as a *set of cells*, so cut it
                # from the hinter too — otherwise every later hint reproduces it
                # and only the macrocell-level no-good above makes progress, one
                # point of a combinatorial space at a time.
                hinter.exclude(hint, only_block=bad)
                hint = None
            continue

        _log(f"routed all blocks after {rounds} round(s), {hint_n} block hint(s)")
        warn_negedge_chain(place, negedge_pairs, block_of)
        return _to_logic_placement(dev, design, place, fplace, in_pad)


def _resolve_goes(dev, design, place, in_pad):
    """Match each GOE-borne enable to a distinct global net, or refuse by name.

    Runs on the FINAL placement, so the z3 placer and the constructive placer are
    held to exactly the same standard — the domain restriction above only
    guarantees a net EXISTS for each signal alone, not that six nets stretch to
    cover them all, and the constructive placer does not model the restriction at
    all. This is the check that makes a wrong answer impossible on either path.
    """
    users = _goe_enables(design)
    if not users:
        return {}
    got = goe.assign(dev, users, place, in_pad)
    if got is None:
        raise PlaceRouteUnsat(
            "cannot give every output enable its own global net: "
            + goe.why_unassignable(dev, users, place, in_pad)
            + f".  The device has {len(goe.NETS)} and each reads a different, "
            f"fixed set of pads and macrocells.")
    for sig, (net, src) in sorted(got.items()):
        _log(f"GOE: {sig} -> {net} (source {src}) for "
             f"{', '.join(sorted(users[sig]))}")
    return got


def _to_logic_placement(dev, design, place, fplace, in_pad):
    outputs = design["outputs"]
    nodes = design.get("nodes", {})
    foldbacks = design.get("foldbacks", {})

    # `fplace` arrives as {(column, block): mc} — one entry per publisher copy —
    # from the constructive placer, or as {column: mc} (exactly one copy, all
    # readers in its block) from the z3 path; normalize to the replicated form.
    blk_of = {m: spec["block"] for m, spec in dev._d["macrocells"].items()}
    if fplace and not isinstance(next(iter(fplace)), tuple):
        fplace = {(fb, blk_of[mc]): mc for fb, mc in fplace.items()}
    # Block-local name of each copy: the first block keeps the column's own
    # name, the rest are named `FB_<k>_<column>`.
    local = {}
    for fb in foldbacks:
        for i, b in enumerate(sorted(b for (f, b) in fplace if f == fb)):
            local[(fb, b)] = fb if i == 0 else f"FB_{i + 1}_{fb}"

    def lname(sig, blk):
        if sig not in foldbacks:
            return sig
        if (sig, blk) not in local:
            raise AssertionError(
                f"column {sig} is read from block {blk} but no copy is placed "
                f"there — replication bookkeeping bug")
        return local[(sig, blk)]

    def localize(term, blk):
        """Rewrite each column literal to the copy readable in `blk`."""
        return [(lname(s, blk), p) for s, p in term]

    logic = {"inputs": {sig: pad + "_PAD" for sig, pad in in_pad.items()},
             "feedbacks": {}, "outputs": {}, "nodes": {}, "foldbacks": {},
             # {GOEn: source}, plus each output's net -- written by `assemble`
             # into `globals.<net>.mux` and the pad macrocell's `oe_mux`.
             "goe": _resolve_goes(dev, design, place, in_pad)}

    # Feedback sources: an output referenced as a literal is read back through
    # its own pad; a buried node through its macrocell feedback ``MC<n>_FB``. A
    # publisher's own wide AND may likewise reference outputs/nodes, so scan those
    # terms too (a foldback *read* is not a feedback — it uses the FLB column).
    literal_groups = []
    for spec in list(outputs.values()) + list(nodes.values()):
        literal_groups.extend(spec["cover"])
        literal_groups.append(spec.get("oe") or [])
    for spec in foldbacks.values():
        literal_groups.append(spec["term"])
    for term in literal_groups:
        for sig, _pol in term:
            if sig in outputs:
                logic["feedbacks"][sig] = \
                    dev._d["macrocells"][place[sig]]["pad"] + "_PAD"
            elif sig in nodes:
                logic["feedbacks"][sig] = place[sig] + "_FB"

    # Cells that carry a foldback publisher on their PT1: their own cover has to
    # start at PT2, because PT1 now feeds the block's FLB column instead of the
    # cell's sum. (`can_host_foldback` already guaranteed the room.)
    hosting = {name for name, mc in place.items()
               if mc in set(fplace.values())}

    def build_cell(name, spec):
        # Split a cover too wide for one macrocell across the cascade chain: fill
        # each expander to its five terms and leave the remainder on the consumer
        # (wide6: 5+1; wide11: 5+5+1). Expanders are
        # listed farthest-first — MC(n-k) feeds MC(n-k+1) ... feeds MC(n).
        blk = blk_of[place[name]]
        cover = [localize(t, blk) for t in spec["cover"]]
        k = _expanders_needed(len(cover), _own_capacity(spec))
        expanders = []
        for i, emc in enumerate(_chain_mcs(place[name], k)):
            chunk = cover[i * CASCADE_PT:(i + 1) * CASCADE_PT]
            expanders.append({"mc": emc,
                              "pterms": {PT_NAMES[j]: list(t)
                                         for j, t in enumerate(chunk)},
                              # a bonded pad must NOT be driven by an expander
                              "drives_pad": dev._d["macrocells"][emc].get("pad")
                              in dev.pinmap})
        cover = cover[k * CASCADE_PT:]                    # what the consumer keeps
        # Lay the remaining terms on the rows this cell's sum actually owns —
        # NOT on PT1..PTn. A row spent on the FLB column (PT1), a product-term
        # clock or clock enable (PT4), or an OE / async-set (PT5) is not the sum's
        # to give, and writing a cover term there destroys that function. See
        # `_sum_rows`.
        rows = _sum_rows(spec, hosting=name in hosting)
        if len(cover) > len(rows):                        # capacity bug, not UNSAT
            raise AssertionError(
                f"{name}: {len(cover)} terms left for rows {rows} — "
                f"_own_capacity and the cascade split disagree")
        pterms = {rows[i]: list(term) for i, term in enumerate(cover)}
        registered = None
        if spec.get("registered"):
            r = spec["registered"]
            if "ptclk" in r:
                registered = {"ptclk": {**r["ptclk"],      # product-term clock (PT4)
                                        "sig": lname(r["ptclk"]["sig"], blk)}}
            else:
                clk_pin = r["clock_pin"]
                if clk_pin not in CLOCK_PIN_TO_GCLK:
                    raise PlaceRouteUnsat(
                        f"{name}: clock pin {clk_pin} is not a global clock pin "
                        f"(must be one of {sorted(CLOCK_PIN_TO_GCLK)})")
                registered = {"gclk": CLOCK_PIN_TO_GCLK[clk_pin]}
                if r.get("clock_invert"):      # negedge: one fuse on the net
                    registered["clock_invert"] = True
            if r.get("async_reset"):
                registered["async_reset"] = r["async_reset"]
            if r.get("async_set"):
                registered["async_set"] = r["async_set"]
            if r.get("ce"):                                # clock enable (PT4)
                registered["ce"] = {**r["ce"],
                                    "term": localize(r["ce"]["term"], blk)}
            if r.get("latch"):
                # Level-sensitive storage. Carried through because this dict is
                # REBUILT key by key rather than copied -- the same reason
                # `attrs` is listed below. Placement does not care: a latch takes
                # the identical macrocell, clock path and product terms, and
                # differs by the one `storage` fuse `assemble` writes from here.
                registered["latch"] = True
        return {"mc": place[name], "pterms": pterms, "expanders": expanders,
                "invert": spec.get("invert", False), "registered": registered,
                "toggle": spec.get("toggle", False),
                # `.pins` attributes ride through to `assemble`, which owns the
                # per-macrocell fields they set (output_driver / low_power /
                # slew_rate). Placement does not care what they are, but must
                # not drop them.
                "attrs": spec.get("attrs", [])}

    # Device options are a property of the DESIGN, not of any cell, so they ride
    # alongside the placement untouched by placement decisions.
    logic["options"] = design.get("options", {})
    for o, spec in outputs.items():
        cell = build_cell(o, spec)
        oe = spec.get("oe")
        cell["oe"] = localize(oe, blk_of[place[o]]) if oe else oe
        # A GOE-borne enable is not a product term and takes no UIM column: the
        # pad's `oe_mux` simply names the net. `localize` would be wrong here --
        # the signal is read by the GLOBAL net, not by this block's array.
        egoe = spec.get("oe_goe")
        cell["oe_goe"] = logic["goe"][egoe][0] if egoe else None
        logic["outputs"][o] = cell
    for nname, spec in nodes.items():
        logic["nodes"][nname] = build_cell(nname, spec)   # buried: no pad, no OE
    # One entry per publisher copy; a nested cube reads its own block's copies.
    for (fb, b), mc in sorted(fplace.items()):
        logic["foldbacks"][local[(fb, b)]] = {
            "mc": mc, "pterm": localize(foldbacks[fb]["term"], b)}
    return logic
