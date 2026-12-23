"""The packer — Yosys ``$sop`` netlist + ``.pins`` → solver design dict.

Reads each output's product-term cover and literal polarities from the
multi-level SOP netlist (``synth_atf.ys``, or ``words.py``'s output), and the pin
assignment from the project's ``.pins`` file. The result feeds
``solver.place_and_route`` directly: Verilog → yosys ``$sop`` → pack →
place+route → assemble.

Handles combinational, registered (D flip-flop and latch, async set/reset, clock
enable, either clock edge), tri-state and ``io`` outputs, product-term clocks and
enables, global output-enable nets, buried nodes, foldback publishing and cascade
expanders. Anything it cannot realise is refused with a ``PackError`` naming it.

``$sop`` decoding matches the proven GAL front end (``synth/gal/front.py``):
``TABLE`` is LSB-first, each input a ``(complement, true)`` bit pair.
"""

import os
import re
import sys
import random
import json
from itertools import combinations

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             os.pardir, "atf15xx"))
import pinsfile                                              # noqa: E402

from model import (PIN_ATTR_FIELD, PIN_ATTR_NO_FUSE, DEVICE_OPTION_FIELD,
                   DEVICE_OPTION_PACKER, DEVICE_OPTION_REFUSED, PD_PIN)

__all__ = ["pack", "PackError", "load_netlist", "parse_pins"]


class PackError(Exception):
    pass


# -- SOP algebra, for flattening multi-level cones -----------------------------
#
# `synth_atf.ys` runs `abc -sop`, which is deliberately MULTI-LEVEL: an 11-term OR
# arrives as a little tree of `$sop` + `$_NOT_` cells over internal nets, not as one
# wide cover. A macrocell realizes ONE sum-of-products, so every internal
# *combinational* net on the way to an output must be inlined into its consumer to
# recover the real cone — then the cascade chain covers whatever is wider than
# five terms.
#
# Registered internal nets are NOT inlined: a flip-flop is a boundary, and its Q is
# read back through the array (a buried register).
#
# A cover here is a list of terms; a term is a frozenset of `(signal, 'P'|'N')`.
# The empty term is constant TRUE, and the empty cover is constant FALSE.
TRUE_SOP = [frozenset()]
FALSE_SOP = []

# Flattening is a distribution, so it can blow up. A block can chain at most 15
# cascade expanders (5 terms each) plus the consumer's own 5 = 80 terms, so beyond
# that no placement exists anyway; stop with a clear message instead of thrashing.
MAX_FLAT_TERMS = 80


def _flip(pol):
    return "N" if pol == "P" else "P"


def _term_and(a, b):
    """AND two product terms -> a term, or None if they contradict (x & ~x)."""
    merged = set(a) | set(b)
    sigs = {}
    for sig, pol in merged:
        if sigs.setdefault(sig, pol) != pol:
            return None
        # x & x = x is handled by the set itself
    return frozenset(merged)


def _cube_key(cube):
    """A total order on product terms. Sets iterate in hash order, which Python
    randomizes per process, so every place a cover's order can influence a choice
    must sort through this — otherwise the same netlist packs differently on
    different runs."""
    return tuple(sorted(cube))


def _absorb(cover):
    """Drop terms implied by a broader one (a | a&b = a). Keeps the cover from
    accumulating redundant product terms across successive distributions —
    cheap, and product terms are the scarce resource."""
    out = []
    # THE LAST KNOWN HASH-ORDER SITE, and it is deliberately NOT fixed here.
    # Ties keep input order, and that input order comes from upstream sets, so
    # `_absorb`'s output -- which becomes the cover order, and hence which
    # product-term ROW each term lands on -- is Python-hash dependent. Adding
    # `_cube_key` as a tie-break would make the fit seed-independent, but moves
    # fuses (12 on `designs/pt4`). `fit.py` pins the hash seed instead, which buys
    # determinism without moving any fusemap.
    for t in sorted(cover, key=len):        # stable: ties keep input order
        if not any(o <= t for o in out):
            out.append(t)
    return out


def _sop_or(a, b):
    seen, out = set(), []
    for t in list(a) + list(b):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return _absorb(out)


def _sop_and(a, b, who):
    out = []
    for ta in a:
        for tb in b:
            t = _term_and(ta, tb)
            if t is not None:
                out.append(t)
    out = _absorb(out)
    if len(out) > MAX_FLAT_TERMS:
        raise PackError(
            f"{who}: flattening the logic cone exceeded {MAX_FLAT_TERMS} product "
            f"terms — wider than a cascade chain can cover on this device")
    return out


def _sop_not(cover, who):
    """Complement an SOP by De Morgan: ~(t1|t2|...) = ~t1 & ~t2 & ...

    Each ~ti is a sum of the term's flipped literals, so this is a product of sums
    distributed back into SOP form — the step that can explode, hence the guard in
    :func:`_sop_and`."""
    if not cover:                                       # ~FALSE = TRUE
        return list(TRUE_SOP)
    result = list(TRUE_SOP)
    for term in cover:
        if not term:                                    # ~TRUE = FALSE
            return list(FALSE_SOP)
        clause = [frozenset([(sig, _flip(pol))]) for sig, pol in term]
        result = _sop_and(result, clause, who)
    return result


def load_netlist(path):
    """Return ``(top_name, top_module)``, ignoring `-lib` blackbox cell modules.

    Reading the netlist with the ATF cell library present leaves the library
    cells (AND2, DFF, …) in the JSON as blackbox modules; the design is the one
    module that is neither a blackbox nor a declared cell library.
    """
    with open(path, encoding="utf-8") as f:
        modules = json.load(f)["modules"]
    # Prefer an explicit top; else the sole non-blackbox module.
    tops = [(n, m) for n, m in modules.items()
            if m.get("attributes", {}).get("top") in (1, "1", "00000000000000000000000000000001")]
    if not tops:
        tops = [(n, m) for n, m in modules.items()
                if not m.get("attributes", {}).get("blackbox")
                and "blackbox" not in m.get("attributes", {})]
    if len(tops) != 1:
        raise PackError(f"cannot identify a single design module among "
                        f"{[n for n, _ in tops] or list(modules)}")
    return tops[0]


def _net_names(mod):
    """Map net bit → signal name. Internal (non-port) nets are named too, from the
    ``netnames`` section, so a product-term literal that references buried logic (a
    node) resolves to a name.

    One net often carries several names — after optimization `dwell[13]` and the
    adder's `$techmap$add$...X[13]` are the *same* net. Prefer the **public** name
    (yosys marks generated ones with a leading `$`), so buried nodes are reported
    as `dwell[13]` rather than a compiler-internal alias. Purely cosmetic, but the
    node names surface in placements, errors and the eventual `.fit` report.

    **Ports win** over any other alias, so primary signals keep their canonical
    names.
    """
    name = {}
    for public in (True, False):                       # public names first
        for nn, info in mod.get("netnames", {}).items():
            if nn.startswith("$") == public:
                continue
            bits = info["bits"]
            for i, b in enumerate(bits):
                if isinstance(b, int):
                    name.setdefault(b, f"{nn}[{i}]" if len(bits) > 1 else nn)
    for pn, p in mod["ports"].items():
        for i, b in enumerate(p["bits"]):
            if isinstance(b, int):                     # not a constant "0"/"1"
                name[b] = f"{pn}[{i}]" if len(p["bits"]) > 1 else pn
    return name


def _fanout(mod):
    """``net -> number of places that read it`` (cell inputs + output ports).

    Tells whether a register's Q is used by more than the one cone in front of it
    — i.e. whether it can be folded into that cone's macrocell or must live in its
    own, read back through the array.
    """
    count = {}
    for c in mod["cells"].values():
        for port, d in c.get("port_directions", {}).items():
            if d != "input":
                continue
            # A register's `E` net is METADATA, not an extra consumer. `words.py`
            # emits the enable BOTH folded into D and on `E`, so counting `E`
            # would inflate that net's fanout purely because we also recorded it
            # — changing `_shared_nets`, changing the cut set, and repacking the
            # whole design differently for no reason at all. Skipping it keeps
            # the mapping bit-identical to what it was before enables were
            # carried, so `ATF_FIT_NO_CE=1` really is the old behaviour.
            # A LATCH's `E` is its gate, a real consumer that has to reach the
            # array (or a global net) like any clock -- so it is counted. Only a
            # register's clock-enable `E` is the metadata this skips.
            if port == "E" and c["type"] in _DFF_FLAVOURS and not _is_latch(c):
                continue
            for b in c["connections"][port]:
                if isinstance(b, int):
                    count[b] = count.get(b, 0) + 1
    for pn, p in mod["ports"].items():
        if p["direction"] in ("output", "inout"):
            for b in p["bits"]:
                if isinstance(b, int):
                    count[b] = count.get(b, 0) + 1
    return count


def _drivers(mod):
    drv = {}
    for c in mod["cells"].values():
        for port, d in c.get("port_directions", {}).items():
            if d == "output":
                for b in c["connections"][port]:
                    drv[b] = c
    return drv


def _decode_sop(cell, nm):
    """``$sop`` cell → list of product terms, each ``[(signal, 'P'|'N'), ...]``."""
    A = cell["connections"]["A"]
    W = int(cell["parameters"]["WIDTH"], 2)
    D = int(cell["parameters"]["DEPTH"], 2)
    T = cell["parameters"]["TABLE"][::-1]              # LSB-first
    terms = []
    for d in range(D):
        row = T[d * 2 * W:(d + 1) * 2 * W]
        lits = []
        for i in range(W):
            neg, pos = row[2 * i], row[2 * i + 1]
            sig = nm.get(A[i])
            if sig is None:
                raise PackError(f"SOP references unnamed net {A[i]}")
            if pos == "1":
                lits.append((sig, "P"))
            elif neg == "1":
                lits.append((sig, "N"))
        if not lits:
            raise PackError("constant-1 product term not yet supported")
        terms.append(sorted(lits))
    return terms


def _sop_cover(net, nm, drv):
    """Cover of a data net: ``(cover, invert)``. ``invert`` set when a ``$_NOT_``
    sits in front of the ``$sop`` (realized by the macrocell XOR). A net driven
    directly by a primary input is a single true literal."""
    cell = drv.get(net)
    if cell is None:                                   # a primary input net
        sig = nm.get(net)
        if sig is None:
            raise PackError(f"data net {net} has no driver and no name")
        return [[(sig, "P")]], False
    invert = False
    if cell["type"] in ("$_NOT_", "$not"):
        invert = True
        return_net = cell["connections"]["A"][0]
        cell = drv.get(return_net)
        if cell is None:                               # ~(primary input)
            sig = nm.get(return_net)
            return [[(sig, "P")]], invert
    if cell["type"] != "$sop":
        raise PackError(f"unexpected data driver {cell['type']!r}; expected $sop")
    return _decode_sop(cell, nm), invert


# Register flavours the packer understands, mapping each to the async control it
# carries. `words.py` emits the `$_DFFE_*` forms for an ENABLED register, with the
# enable BOTH folded into D and present on `E` (an idempotent pair -- see the
# comment at its emit site). Reading `E` is what lets the enable move onto the
# macrocell's PT4 clock enable; ignoring it is always safe.
# `(async control, has enable, clocks on the RISING edge)`. The N-flavours are
# the same cells on the falling edge; the difference is resolved by ONE fuse on
# the global clock net (`globals.GCLK*.invert`), never by extra logic, so nothing
# downstream of `_registered_spec` has to know about it.
_DFF_FLAVOURS = {
    "$_DFF_P_":     (None,  False, True),
    "$_DFF_PP0_":   ("rst", False, True),
    "$_DFF_PP1_":   ("set", False, True),
    "$_DFFE_PP_":   (None,  True,  True),
    "$_DFFE_PP0P_": ("rst", True,  True),
    "$_DFFE_PP1P_": ("set", True,  True),
    "$_DFF_N_":     (None,  False, False),
    "$_DFF_NP0_":   ("rst", False, False),
    "$_DFF_NP1_":   ("set", False, False),
    "$_DFFE_NP_":   (None,  True,  False),
    "$_DFFE_NP0P_": ("rst", True,  False),
    "$_DFFE_NP1P_": ("set", True,  False),
    # A transparent latch is the same macrocell with `storage` flipped, and its
    # GATE arrives on the clock input -- the two differ by ONE fuse (`storage`).
    # So it is a flavour here rather than a
    # parallel code path: everything from `_registered_spec` down (global net vs
    # PT4, placement, routing, capacity) is the register machinery unchanged, and
    # only `assemble` reads `latch` to pick the other value of that one fuse.
    "$_DLATCH_P_":  (None,  False, True),
}

# The subset of `_DFF_FLAVOURS` that is level-sensitive. Kept as its own set so a
# reader of `spec['registered']['latch']` can find what puts it there.
_LATCH_CELLS = frozenset({"$_DLATCH_P_"})

# Cell-type prefixes that mean "a storage element the packer must not mistake for
# combinational logic". `$_DLATCH` is in the list for the same reason `$_SDFF` is:
# it names a flavour we may not handle, and the refusal must say so by name
# rather than fall through to "internal bookkeeping error".
_STORAGE_PREFIXES = ("$_DFF", "$_SDFF", "$dff", "$_DLATCH", "$dlatch")


def _is_latch(cell):
    """True when this cell is level-sensitive (a transparent latch)."""
    return cell is not None and cell["type"] in _LATCH_CELLS


def _clock_net(cell):
    """The net that drives this storage cell's clock input.

    A register carries it on ``C``; yosys's ``$_DLATCH_P_`` carries its gate on
    ``E`` instead. Both reach the same macrocell input -- global net or PT4 --
    so this is a spelling difference, and it lives in ONE function because the
    two names are otherwise indistinguishable at the call sites (``E`` on a
    ``$_DFFE_*`` is a clock ENABLE, which is a different thing entirely)."""
    return cell["connections"]["E" if _is_latch(cell) else "C"][0]


def _dff_controls(cell):
    """``(reset_net, set_net, enable_net)`` for a register cell, or None if the
    type is not one the packer handles. A constant async control is an unused
    one (a power-up init), and reads as absent."""
    flavour = _DFF_FLAVOURS.get(cell["type"])
    if flavour is None:
        return None
    kind, has_en, _pos = flavour
    reset_net = set_net = None
    if kind is not None:
        r = cell["connections"]["R"][0]
        if isinstance(r, int):
            if kind == "rst":
                reset_net = r
            else:
                set_net = r
    en_net = cell["connections"]["E"][0] if has_en else None
    return reset_net, set_net, (en_net if isinstance(en_net, int) else None)


def _oe_term(net, nm, drv):
    """A tri-state enable, as either a PT5 cube or a whole cone for a GOE net.

    Returns ``("pt", cube)`` when the enable is a single uninverted product term
    — an AND of literals, which PT5 holds directly and which costs no macrocell.

    Returns ``("goe", net, cover, invert)`` for anything wider: an OR, or an
    inverted cone. A macrocell's `oe_mux` reaches only `GND`, `GOE1..6` and
    `VCC_pt5` — there is NO local feedback path to a pad's own enable — so such
    an enable has exactly one home on this device: a cell computes it and one of
    the six global nets carries it to the pads (`goe.py`).
    """
    cover, invert = _sop_cover(net, nm, drv)
    if not invert and len(cover) == 1:
        return ("pt", cover[0])
    return ("goe", net, cover, invert)


def _reset_signal(net, nm, drv):
    """The global-clear pin feeding a register's async reset, as
    ``(signal, active_low)``.

    Accepts the pin directly (an active-high reset) or inverted (the ``!rstn``
    active-low form — abc realizes it as a single-literal ``$sop`` or a
    ``$_NOT_``). ``active_low`` is true when the pin is used complemented, which
    selects the global GCLR-net inversion. Anything wider than one literal of one
    signal is a logic cone, not a global clear, and is rejected."""
    cover, invert = _sop_cover(net, nm, drv)
    lits = [lit for term in cover for lit in term]
    if len(cover) != 1 or len({sig for sig, _pol in lits}) != 1:
        raise PackError("async reset must be a single global-clear pin, not logic")
    sig, pol = lits[0]
    active_low = (pol == "N") ^ invert
    return sig, active_low


def _output_cone(mod, bit, nm, drv, fanout=None):
    """Walk an output bit's driver chain down to the net carrying its logic cone.

    Returns ``(data_net, oe, oe_cone, clock_net, reset_net, set_net, dff)`` — the
    same peeling :func:`_cover_for` does, but it stops at the *net* and leaves
    decoding to the dual-rail flattener (which must recurse through drivers, so it
    needs nets, not an already-decoded cover).

    ``oe`` is the single-product-term (PT5) enable of a tri-state output, else
    None. ``oe_cone`` is ``(net, cover, invert)`` for an enable too wide for PT5,
    which becomes a macrocell feeding a GOE net (:mod:`goe`); at most one of the
    two is ever set;
    ``clock_net`` is set for a registered output (its D-cone becomes the cover);
    ``reset_net`` is a real async-clear net (routing to the global GCLR), if any;
    ``set_net`` is a real async-*set* net (``$_DFF_PP1_`` — realized per-macrocell
    on PT5 as ``pt5_func=as``, since the fabric has no global preset), if any;
    ``dff`` is the register cell itself (or None) so the caller can try the XOR
    self-toggle re-encoding (:func:`_toggle_cover`) on its D-cone.
    """
    cell = drv.get(bit)
    if cell is None:
        raise PackError(f"output net {bit} has no driver (unconnected?)")
    oe = oe_cone = None
    data_net = bit
    tristate = False
    if cell["type"] in ("$_TBUF_", "$tribuf"):
        conns = cell["connections"]
        if not isinstance(conns["E"][0], str):         # a real net, not const 0/1
            kind, *rest = _oe_term(conns["E"][0], nm, drv)
            if kind == "pt":
                oe = rest[0]
            else:
                oe_cone = tuple(rest)                  # (net, cover, invert)
        data_net = conns["A"][conns["Y"].index(bit)]
        cell = drv.get(data_net)
        tristate = True
    if (tristate and cell is not None
            and cell["type"].startswith(("$_DFF", "$_SDFF", "$dff"))
            and (fanout or {}).get(data_net, 0) > 1):
        # A register feeding a tri-state pad whose Q ALSO goes elsewhere is a
        # macrocell in its own right and cannot be folded into this output.
        # Folding would replicate one shared register into every reader:
        # breakout_test's `pulse` (= dwell[13]) drives all 28 pads, so absorbing it
        # would demand 28 copies of that counter bit, each carrying its 14-term
        # next-state cone — 28 macrocells where one will do. Leave it buried;
        # this output reads its Q back through the array.
        return data_net, oe, oe_cone, None, None, None, None
    if cell is not None and cell["type"] in _DFF_FLAVOURS:
        # The async control net R (present on the PP0/PP1 flavours, absent on the
        # plain P):
        #   $_DFF_PP0_ -> async RESET (Q->0), routes to the device-global GCLR;
        #   $_DFF_PP1_ -> async SET   (Q->1), realized per-macrocell on PT5
        #                 (pt5_func=as), since the fabric has no global preset.
        # A constant R is an unused control (e.g. a power-up init) — ignored.
        reset_net, set_net, _en = _dff_controls(cell)
        return (cell["connections"]["D"][0], oe, oe_cone,
                _clock_net(cell), reset_net, set_net, cell)
    if cell is not None and cell["type"].startswith(_STORAGE_PREFIXES):
        raise PackError(f"registered output with reset/enable ({cell['type']}) "
                        "not yet supported")
    return data_net, oe, oe_cone, None, None, None, None


def _oe_goe_node(oe_cone, nodes, flats, nm, drv):
    """Register (once) the buried cell that computes a GOE-carried enable.

    Keyed on the enable NET, so a bus whose pads share one enable shares one
    macrocell and one global net — which is the whole reason the fabric has six
    of these rather than a per-pin term.

    The cover is built by :func:`_choose_encoding`, the same path every other
    cone takes, so a multi-level enable is flattened (and its own internal nets
    are collected as nodes) exactly like any logic. Building it from the raw
    ``_sop_cover`` would have quietly mishandled anything deeper than one level.
    """
    net, _cover, _invert = oe_cone
    name = f"{nm.get(net) or net}$oe"
    if name not in nodes:
        cover, invert, toggle = _choose_encoding(
            flats, net, None, nm, drv, None, f"output-enable {name}")
        nodes[name] = {"cover": cover, "invert": invert, "toggle": toggle,
                       "registered": None}
    return name


def _registered_spec(clock_net, reset_net, nm, drv, pins, who, set_net=None,
                     posedge=True, latch=False):
    """Registered-cell spec (``{'clock_pin', ['async_reset'], ['async_set']}``) for
    a register's clock/reset/set nets, or ``None`` when combinational. Shared by
    pinned outputs and buried register nodes — the clock/clear pins are validated
    identically.

    The clock is a low-skew **global clock** (``{'clock_pin'}``) when its source is a
    dedicated global-clock pin (``clk`` role); otherwise it is a **product-term
    clock** (``{'ptclk': {'sig'}}`` — PT4, ``pt4_func=clk``), with the clock signal
    routed as an ordinary array input. synth_atf legalizes every flop to
    ``$_DFF_P_`` (posedge), so the clock literal is always used true.

    ``async_reset`` routes to the device-global clear (GCLR), so its source must be
    the dedicated ``clr`` pin. ``async_set`` has no global net on this fabric; it is
    realized on the macrocell's PT5 (``pt5_func=as``) as a one-literal product term,
    so its source is recorded as ``{'sig', 'active_low'}`` for the router to bring
    into the array and the assembler to place on PT5. (In practice the set signal is
    the same reset pin used for GCLR, now also feeding the array.)

    ``posedge=False`` (a ``negedge`` register) sets ``clock_invert``, which the
    assembler turns into the ONE fuse the global clock net has for it
    (``globals.GCLK*.invert``). It costs no logic and no product term, and it is a
    property of the NET -- so every register on that net inverts together, and the
    conflict is checked in :func:`_check_clock_polarity`, not here.

    ``latch=True`` marks the cell level-sensitive (``$_DLATCH_P_``). It records a
    ``latch`` key and changes NOTHING else: the gate takes the same clock path a
    register's clock does, on either a global net or PT4, because on this fabric
    it is the same input. The assembler turns the key into the one ``storage``
    fuse that separates the two."""
    if clock_net is None:
        return None
    clk_sig = nm.get(clock_net)
    if clk_sig in pins and pins[clk_sig]["role"] == "clk":
        spec = {"clock_pin": pins[clk_sig]["pin"]}         # low-skew global clock
        if not posedge:
            spec["clock_invert"] = True                    # globals.GCLK*.invert
    elif clk_sig in pins:
        if not posedge:
            raise PackError(
                f"{who}: negedge on the PRODUCT-TERM clock {clk_sig!r} is not "
                "supported. The falling-edge fuse belongs to the global clock "
                "nets (GCLK1/2/3); a PT clock has none, and would need the term's "
                f"literal complemented -- a separate change. Put {clk_sig!r} on a "
                "dedicated clock pin (35, 37 or 40) with role `clk`.")
        spec = {"ptclk": {"sig": clk_sig}}                 # product-term clock (PT4)
    else:
        raise PackError(f"{who}: clock maps to {clk_sig!r}, which is neither a "
                        "global-clock pin nor a pin — internal product-term clocks "
                        "are not yet supported")
    if reset_net is not None:
        rst_sig, active_low = _reset_signal(reset_net, nm, drv)
        if rst_sig not in pins or pins[rst_sig]["role"] != "clr":
            raise PackError(f"{who}: async reset maps to {rst_sig!r}, "
                            "not a clr-role pin")
        spec["async_reset"] = {"active_low": active_low}
    if set_net is not None:
        set_sig, active_low = _reset_signal(set_net, nm, drv)
        if set_sig not in pins:
            raise PackError(f"{who}: async set maps to {set_sig!r}, "
                            "which has no pin assignment")
        spec["async_set"] = {"sig": set_sig, "active_low": active_low}
    if latch:
        spec["latch"] = True
    return spec


# -- cover complement and expansion -------------------------------------------
#
# Complementing an SOP by distributing De Morgan (:func:`_sop_not`) is the naive
# way and it explodes: the product of ten 4-literal sums is 4^10 cubes before
# absorption. The standard remedy is the **unate recursive paradigm** — split on a
# variable, complement each cofactor, and recombine — which stays near the size of
# the answer instead of the size of the intermediate. That in turn makes cube
# EXPANSION possible: a literal may be dropped from a product term exactly when the
# widened cube still misses the complement (it is then still implied by the
# function), and dropping literals is what lets adjacent terms merge and the cover
# collapse. This is the cheap half of espresso, and it is what turns a counter's
# XOR self-toggle sum from "wider than the cone" into "three terms".

MAP_RESCORE = int(os.environ.get("ATF_FIT_MAP_RESCORE", "8"))
                              # cut sets from the mapper re-scored for real

# ATF_FIT_CUT_BEAM widens the cut-set search from a single greedy chain to a beam
# of that width. INSTRUMENTATION ONLY in the sense that 1 is the shipped value
# and reproduces the greedy descent exactly; larger values explore more cut sets
# at linear cost in the (cheap) model scorer. A beam is the cheapest way to widen
# cut selection without changing the cost model.
_CUT_BEAM = max(1, int(os.environ.get("ATF_FIT_CUT_BEAM", "1") or 1))
MAX_COMPLEMENT = 400          # give up rather than thrash on a pathological cover


def _cofactor(cover, sig, pol):
    """Shannon cofactor: the cover under ``sig = pol``."""
    out = []
    for cube in cover:
        if (sig, _flip(pol)) in cube:
            continue                                   # cube is false here
        out.append(cube - {(sig, pol)})
    return _absorb(out)


# `_complement` is asked for the same cover over and over: on `tests/sharecnt`,
# about 3.9 million calls over 61 000 distinct covers. The memo is keyed
# on the cover's order AND each cube's own iteration order, because the result's
# order depends on both (De Morgan on a single cube keeps its literal order), so
# a cached answer is the one a fresh call would give, in the same order. A pure
# function of its key; `pack()` clears it to bound its size.
_COMPLEMENT_MEMO = {}


def _complement(cover):
    """``~cover`` as a cover, by unate recursive complementation. Raises
    :class:`PackError` if the result outgrows :data:`MAX_COMPLEMENT`."""
    key = tuple(tuple(c) for c in cover)
    got = _COMPLEMENT_MEMO.get(key)
    if got is None:
        try:
            got = _complement_uncached(cover)
        except PackError as e:
            got = e
        _COMPLEMENT_MEMO[key] = got
    if isinstance(got, PackError):
        raise PackError(str(got))
    return list(got)


def _complement_uncached(cover):
    cover = _absorb([frozenset(t) for t in cover])
    if not cover:
        return list(TRUE_SOP)                          # ~0 = 1
    if any(not cube for cube in cover):
        return list(FALSE_SOP)                         # a tautology cube ⇒ ~f = 0
    if len(cover) == 1:
        return [frozenset([(s, _flip(p))]) for s, p in cover[0]]   # De Morgan
    # Split on the most-used variable: it is the one that shrinks both cofactors.
    count = {}
    for cube in cover:
        for sig, _p in cube:
            count[sig] = count.get(sig, 0) + 1
    sig = max(sorted(count), key=lambda s: count[s])
    pos, neg = _complement(_cofactor(cover, sig, "P")), \
        _complement(_cofactor(cover, sig, "N"))
    both = set(pos) & set(neg)                         # independent of `sig`
    out = sorted(both, key=_cube_key)
    out += [c | {(sig, "P")} for c in pos if c not in both]
    out += [c | {(sig, "N")} for c in neg if c not in both]
    out = _absorb(out)
    if len(out) > MAX_COMPLEMENT:
        raise PackError(f"complementing a {len(cover)}-term cover exceeded "
                        f"{MAX_COMPLEMENT} terms")
    return out


def _expand(cover, comp):
    """Drop every literal a product term does not need. A literal is unnecessary
    when the widened cube still conflicts with every cube of the complement — i.e.
    it covers no point where the function is 0."""
    out = []
    for cube in sorted(cover, key=len, reverse=True):
        cube = set(cube)
        for lit in sorted(cube):
            trial = cube - {lit}
            if all(_conflicts(trial, d) for d in comp):
                cube = trial
        out.append(frozenset(cube))
    return _absorb(out)


def _minimize(cover):
    """Reduce an SOP: expand each product term against the cover's complement, then
    merge adjacent terms (`Q·t + ~Q·t = t`) and absorb, to a fixpoint.

    Not guaranteed prime-minimal, but it collapses the `Q·~D1 + ~Q·D0` XOR
    decomposition back to a tight cover — enough to tell whether the self-toggle
    sum beats the flattened cone. Expansion is skipped (leaving the older
    merge-only behaviour) when the complement is too big to compute.
    """
    cover = _absorb([frozenset(t) for t in cover])
    while True:
        try:
            cover = _expand(cover, _complement(cover))
        except PackError:
            pass                               # merge-only; still correct
        before = len(cover)
        cover = _merge_adjacent(cover)
        if len(cover) == before:
            return cover


def _merge_adjacent(cover):
    """Quine-McCluskey combine to a fixpoint: two terms differing in exactly one
    signal's polarity merge into the smaller cube covering both."""
    changed = True
    while changed:
        changed = False
        out = list(cover)
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if len(a) != len(b):
                    continue
                diff = a ^ b                      # symmetric difference of literals
                if len(diff) == 2:
                    (s0, _p0), (s1, _p1) = tuple(diff)
                    if s0 == s1:                  # same signal, opposite polarity
                        merged = a & b            # the common literals
                        cover = _absorb([merged] + [t for k, t in enumerate(out)
                                                    if k not in (i, j)])
                        changed = True
                        break
            if changed:
                break
    return cover


def _conflicts(t0, t1):
    """Two product terms conflict (their AND is unsatisfiable) iff some signal
    appears in opposite polarities."""
    d = dict(t0)
    return any(s in d and d[s] != p for s, p in t1)


def _toggle_cover(dff, nm, drv, flat, who):
    """Return the XOR self-toggle sum ``S = D ⊕ Q`` for a register, as a
    product-term cover, or None if it can't be formed.

    A macrocell whose flip-flop XORs in its own ~Q (`xor_b_mux=ff_qn`) realizes
    ``D = sum ⊕ Q``; so ANY register can be encoded by putting ``S = D ⊕ Q`` on the
    sum. It is worth doing when ``S`` is narrower than the flattened cone — a
    counter's wide 2-level "stay" OR (`Q & ~carry`, k+1 terms) collapses, since:

      * a **clean** counter bit `D = Q ⊕ E` (E independent of Q, e.g. `dwell[k]`)
        gives ``S = E`` — one product term for the carry;
      * a bit whose flip also depends on itself (a mod-N wrap, e.g. `index[≥2]`)
        gives a small ``S`` that *does* reference Q (routed back like any feedback).

    Computed exactly from the Shannon cofactors `D = Q·D1 + ~Q·D0`:
    ``S = Q·~D1 + ~Q·D0``, then :func:`_minimize` collapses it (the clean case folds
    `Q·D0 + ~Q·D0` back to `D0`). D is flattened first so Q hidden inside `abc`'s
    intermediate carry nets is exposed. See ``assemble.XOR_SELF_TOGGLE_CONFIG`` for
    the fuse recipe.
    """
    q_sig = nm.get(dff["connections"]["Q"][0])
    if q_sig is None:
        return None
    try:
        cover = flat.rail(dff["connections"]["D"][0], True, who)   # D, positive
        qp, qn = (q_sig, "P"), (q_sig, "N")
        d0, d1 = [], []                            # cofactors D|Q=0 , D|Q=1
        for t in cover:
            rest = frozenset(l for l in t if l[0] != q_sig)
            if qp in t:
                d1.append(rest)
            elif qn in t:
                d0.append(rest)
            else:                                  # Q-independent term: in both
                d0.append(rest)
                d1.append(rest)
        not_d1 = _complement(_absorb(d1))          # ~D1  (may raise if it explodes)
        s = _minimize([t | {qn} for t in _absorb(d0)]
                      + [t | {qp} for t in not_d1])
    except PackError:
        return None
    if s == FALSE_SOP:
        return None                                # S = 0 ⇒ D = Q (a no-op flop)
    if any(not t for t in s):
        return [[]]                                # S = 1 ⇒ VCC sum: D = ~Q
    return _as_cover(s, who)


def _choose_encoding(flats, d_net, dff, nm, drv, registered, who):
    """Pick a cell's cover, over every flattening in ``flats`` (see :func:`_pack`:
    one that reads the shared cut nodes back, one that inlines them) — whichever
    yields the fewest product terms wins, ties going to the first.

    Cutting a shared net out helps most cones but can hurt one that *contains* the
    cut: `tests/spichip`'s `div_zero` node hides `div_cnt[0]` from its own register's XOR
    self-toggle, which needs to see its Q to cancel. Publishing a node does not
    oblige anyone to read it, so each cell decides for itself.
    """
    best = err = None
    for flat in flats:
        try:
            got = _choose_encoding_1(flat, d_net, dff, nm, drv, registered, who)
        except PackError as e:
            err = err or e
            continue
        if best is None or len(got[0]) < len(best[0]):
            best = got
    if best is None:
        raise err
    return best


def _choose_encoding_1(flat, d_net, dff, nm, drv, registered, who):
    """Pick a register's cover: the XOR self-toggle (`D = Q ⊕ E`) when it strictly
    reduces product terms, else the ordinary flattened cone.

    Returns ``(cover, invert, toggle)``. The strict-reduction rule keeps the toggle
    to where it pays — a wide "stay" OR collapsing to a narrow `flip` — and leaves
    small registers (a lone `q<=~q`, a plain `q<=d`) on their 2-level encoding.
    """
    # `set xor off` in the `.pins` withdraws the macrocell XOR from the packer's
    # options, so a register can only take its 2-level encoding. That disables
    # the XOR SELF-TOGGLE, which is the only thing this fitter uses the gate for
    # and is what makes `designs/breakout_test` fit at all.
    tog = (_toggle_cover(dff, nm, drv, flat, who)
           if (registered and dff and _OPT.get("xor", "on") == "on") else None)
    try:
        cover, invert = _best_polarity(flat, d_net, who)
    except PackError:
        if tog is not None:                        # cone too wide to flatten, but it
            return tog, False, True                # is a toggle — the whole point
        raise
    if tog is not None and len(tog) < len(cover):
        return tog, False, True
    return cover, invert, False


class _Flattener:
    """Flatten a multi-level cone into ONE sum-of-products, carrying **both
    polarities**.

    `abc -sop` builds a tree, and it expresses ORs as inverted ANDs: `wide6`'s
    six-term cone arrives as ``y = ~(~n1 & ~n2)``. Distributing straight through
    those NOTs is a De Morgan explosion — it yields the complement's 2^6 = 64
    terms for a cone that is really 6. So each net is expanded on demand in the
    polarity the consumer wants:

      * a ``$_NOT_`` just **swaps rails** — free, no distribution;
      * a ``$sop`` gives its positive rail directly, and its negative rail by De
        Morgan at that level (the one step that can blow up, hence the guard).

    Boundaries (never inlined — each is a real macrocell whose value the array
    reads back): primary inputs, output ports, internal *registered* nets, and the
    shared combinational nets :func:`_cut_candidates` selects. Everything else is
    an intermediate node `abc` invented; a macrocell has no place for it, so it is
    substituted into whatever reads it. A multi-fanout node that is *not* cut is
    inlined into each consumer, duplicating its logic into every one of them.
    """

    def __init__(self, nm, drv, boundary_nets):
        self._nm, self._drv = nm, drv
        self._boundary = boundary_nets
        self._memo, self._active = {}, set()

    def _is_boundary(self, net, skip):
        cell = self._drv.get(net)
        if cell is None:
            return True                                 # primary input / constant
        if cell["type"].startswith(("$_DFF", "$_SDFF", "$dff")):
            return True                                 # a register's Q
        # `skip` is the net we were asked to expand: it is usually an output port
        # bit, and we must look *through* it rather than stop on it. It never
        # exempts the two checks above — a cone that starts at a primary input or
        # a register Q really does end there.
        return net in self._boundary and net != skip

    def rail(self, net, want_pos, who, skip=None):
        """SOP for ``net`` (or its complement when ``want_pos`` is False)."""
        if self._is_boundary(net, skip):
            sig = self._nm.get(net)
            if sig is None:
                raise PackError(f"{who}: cone references unnamed net {net}")
            return [frozenset([(sig, "P" if want_pos else "N")])]
        key = (net, want_pos)
        if key in self._memo:
            return self._memo[key]
        if key in self._active:
            raise PackError(f"{who}: combinational cycle through net {net}")
        cell = self._drv.get(net)
        self._active.add(key)
        try:
            if cell["type"] in ("$_NOT_", "$not"):
                sop = self.rail(cell["connections"]["A"][0], not want_pos, who)
            elif cell["type"] == "$sop":
                sop = self._sop_rail(cell, want_pos, who)
            else:
                raise PackError(f"{who}: unexpected cone driver {cell['type']!r}; "
                                f"expected $sop or $_NOT_")
        finally:
            self._active.discard(key)
        self._memo[key] = sop
        return sop

    def _sop_rail(self, cell, want_pos, who):
        terms = _decode_sop_nets(cell)
        if want_pos:
            # OR over terms, AND over each term's literals.
            out = FALSE_SOP
            for term in terms:
                acc = list(TRUE_SOP)
                for net, pol in term:
                    acc = _sop_and(acc, self.rail(net, pol == "P", who), who)
                    if not acc:
                        break
                out = _sop_or(out, acc)
            return out
        # De Morgan at this level: ~(t1|t2|...) = ~t1 & ~t2 & ...,
        # and ~ti = OR of the term's literals in the OPPOSITE rail.
        out = list(TRUE_SOP)
        for term in terms:
            clause = FALSE_SOP
            for net, pol in term:
                clause = _sop_or(clause, self.rail(net, pol != "P", who))
            out = _sop_and(out, clause, who)
        return out


def _decode_sop_nets(cell):
    """``$sop`` -> list of product terms as ``[(net, 'P'|'N'), ...]`` (nets, not
    names, so the flattener can recurse into the driver of each literal)."""
    A = cell["connections"]["A"]
    W = int(cell["parameters"]["WIDTH"], 2)
    D = int(cell["parameters"]["DEPTH"], 2)
    T = cell["parameters"]["TABLE"][::-1]              # LSB-first
    terms = []
    for d in range(D):
        row = T[d * 2 * W:(d + 1) * 2 * W]
        lits = []
        for i in range(W):
            neg, pos = row[2 * i], row[2 * i + 1]
            if pos == "1":
                lits.append((A[i], "P"))
            elif neg == "1":
                lits.append((A[i], "N"))
        if not lits:
            raise PackError("constant-1 product term not yet supported")
        terms.append(lits)
    return terms


def _best_polarity(flat, net, who):
    """Return ``(cover, invert)`` — the cheaper of the two polarities.

    A macrocell can invert its sum for free (the XOR), so a cone may be realized as
    either `sum` or `~sum`; pick whichever needs fewer product terms. Inversion is
    taken only when it **strictly** saves terms
    (`designs/invert`: `y=~a` is PT1=~a with the XOR *not* inverting, not PT1=a
    with it inverting). `ngate` shows the other side: `~(a&b)` is 1 term inverted
    against 2 direct, so it inverts.

    This is what rescues wide cones: `wide6`'s direct form is 6 terms and its
    inverted form is the 2^6 = 64 the De Morgan distribution produces.

    Either rail may blow past the guard; that is a reason to use the other, not to
    fail.
    """
    def try_rail(want_pos):
        try:
            return flat.rail(net, want_pos, who, skip=net)
        except PackError as e:
            if "exceeded" not in str(e):
                raise
            return None
    pos, neg = try_rail(True), try_rail(False)
    if pos is None and neg is None:
        raise PackError(f"{who}: cone is too wide in either polarity "
                        f"(> {MAX_FLAT_TERMS} product terms)")
    if pos is None:
        return _as_cover(neg, who), True
    if neg is None:
        return _as_cover(pos, who), False
    if len(neg) < len(pos):
        return _as_cover(neg, who), True
    return _as_cover(pos, who), False


def _as_cover(sop, who):
    """SOP (frozensets) -> the solver's cover form (sorted lists of literals)."""
    if not sop:
        raise PackError(f"{who}: cone is constant 0 — a constant output is not "
                        f"yet supported")
    for term in sop:
        if not term:
            raise PackError(f"{who}: cone is constant 1 — a constant output is "
                            f"not yet supported")
    return [sorted(term) for term in sop]


def _registered_of(nm, drv):
    """``name -> is this net driven by a flip-flop?`` — a register is a boundary
    the flattener must never inline (its Q is read back through the array)."""
    net_of = {}
    for net, name in nm.items():
        net_of.setdefault(name, net)

    def is_reg(name):
        net = net_of.get(name)
        if net is None:
            return False
        cell = drv.get(net)
        return cell is not None and cell["type"].startswith(("$_DFF", "$_SDFF", "$dff"))
    return is_reg


def _collect_nodes(mod, nm, drv, design, pins, flats, seed=None):
    """Materialize every internal **register** a cover references as a buried node.

    Combinational internal nets are gone by now — the flattener inlined them into
    whatever read them, which is what a macrocell's single sum-of-products
    requires. What remains are internal *registered* nets: real macrocells whose Q
    reaches the array through ``MC<n>_FB``. Their D-cones are flattened the same
    way, and *their* literals walked in turn.

    ``seed`` pre-supplies buried nodes the caller already built — async-set
    registers split off a pinned output, and the shared combinational nets cut out
    of the cones (:func:`_cut_candidates`). Their own literals are walked too, so
    any register buried inside them is collected in turn.

    A register's D-cone may reference itself or other registers — sequential
    feedback the flop breaks, not a combinational loop. That needs no special care
    here: the flattener stops at every register boundary, so no cycle can form.
    """
    net_of = {}
    for net, name in nm.items():
        net_of.setdefault(name, net)
    inputs, outputs = set(design["inputs"]), set(design["outputs"])

    def literals(spec):
        for term in spec["cover"]:
            yield from (s for s, _ in term)
        for s, _ in spec.get("oe") or []:
            yield s

    nodes = dict(seed or {})

    def visit(name):
        if name in inputs or name in outputs or name in nodes:
            return
        net = net_of.get(name)
        if net is None:
            raise PackError(f"internal node {name!r} has no net in the netlist")
        cell = drv.get(net)
        if cell is None and name in pins:
            # A `clk`/`clr` pin read as ordinary array DATA (`tests/setclr`
            # reads RSTn both as the global clear and as a literal). It is a primary input,
            # not an internal node; `_pack` gives it a UIM column afterwards.
            return
        if cell is None or not cell["type"].startswith(_STORAGE_PREFIXES):
            raise PackError(f"internal combinational node {name!r} survived "
                            f"flattening — internal bookkeeping error")
        if cell["type"] not in _DFF_FLAVOURS:
            raise PackError(f"buried register {name!r}: {cell['type']} "
                            f"(reset/enable flavour) not yet supported")
        reset_net, set_net, _en = _dff_controls(cell)
        registered = _registered_spec(_clock_net(cell), reset_net,
                                      nm, drv, pins, f"node {name}", set_net=set_net,
                                      posedge=_DFF_FLAVOURS[cell["type"]][2],
                                      latch=_is_latch(cell))
        # A buried register is usually a counter/toggle bit — realize `D = Q ⊕ E`
        # as an XOR self-toggle when it saves product terms.
        cover, invert, toggle = _choose_encoding(
            flats, cell["connections"]["D"][0], cell, nm, drv, registered,
            f"node {name}")
        nodes[name] = {"cover": cover, "invert": invert, "toggle": toggle,
                       "registered": registered}
        for s in literals(nodes[name]):
            visit(s)

    for spec in list(design["outputs"].values()) + list((seed or {}).values()):
        for s in literals(spec):
            visit(s)
    return nodes


# -- foldback: an OR of literals for the price of one --------------------------
#
# A macrocell may publish ONE product term on its spare PT1 (`pt1_mux=flb`) onto a
# block-local column that any product term in the block can read as a single
# literal. **That column carries the cube's COMPLEMENT**, so what a reader gets is
#
#     ~(l1 & l2 & … & lk)  =  ~l1 | ~l2 | … | ~lk
#
# — an OR of literals. Written inline that OR costs one product term per literal,
# because it has to be distributed against whatever else the term contains; read
# off the foldback column it costs one literal. So the way to realise the OR
# `s1 + s2 + … + sk` is to publish its **De Morgan dual** `~s1 & ~s2 & … & ~sk`.
#
# A down-counter's borrow chain is a series of these — `!q0 & !q1`, then 3 bits,
# 4, and 5 ("counter is zero") — each one cube, each read as one literal, which
# keeps every counter bit at 3-5 product terms where the flattened form needs
# 13-31.
#
# (Substituting a cube into terms that already contain it is literal sharing, and
# saves nothing. The complement direction is the one that pays.)


# -- product-term clock enable (PT4) ------------------------------------------
#
# A macrocell has a real per-cell CLOCK ENABLE on PT4 (`pt4_func=ce`,
# `pt4_mux=clk_ce`): while that one product term is false the register holds,
# costing the cover nothing. `words.py` cannot use it — it has no notion of
# macrocells — so it folds an enable into D as `EN ? D : Q` and additionally
# hands the enable over on the FF's `E` net (an idempotent pair; see its emit
# site). This pass takes the fold back out.
#
# THE ALGEBRA, and why it is a cofactor rather than a rewrite:
#
#   plain encoding   D_folded = EN·D + ~EN·Q      ⇒  D_folded|EN=1 = D
#   toggle encoding  S_folded = (EN?D:Q) ⊕ Q
#                             = EN·(D⊕Q)          ⇒  S_folded|EN=1 = S
#
# Either way the enabled function is exactly the Shannon cofactor of the packed
# cover at EN=1, so nothing has to be re-derived from the netlist: cofactor the
# cover we already have, re-minimize, and let PT4 carry EN. The toggle identity
# is the striking one — `S_folded = EN·S` means EVERY product term of an enabled
# toggle carries the whole enable cube, which is precisely what `tests/spichip`'s
# `div_cnt` cones look like (all five bits, every term, the same three literals).
#
# TWO THINGS THIS MUST CHECK, not assume:
#   1. PT4 is ONE product term, so the enable has to be a single cube — and every
#      literal of it must be a signal that still EXISTS after packing (a pin, a
#      port, or a materialized node). An enable literal that got inlined into its
#      readers has no array source to route from.
#   2. The rewrite must be equivalence-checked against the cover it replaces.
#      `_collapse_nodes` shipped a complement-for-cover substitution that its own
#      guard could not see because the guard shared the defect; here the check is
#      run against the ORIGINAL cover, reconstructing `EN·new + ~EN·Q` and
#      comparing functions, so it cannot agree with a wrong cofactor by
#      construction.
#
# Taking it costs PT4 (capacity 5→4), so it is taken only when it actually pays.


def _ce_cube(en_net, nm, drv):
    """The enable as a SINGLE product term of literals, or None if it is not one.

    PT4 holds one cube. An OR-shaped or inverted enable does not fit and is left
    folded into D, which is always correct — just wider."""
    if en_net is None:
        return None
    try:
        cover, invert = _sop_cover(en_net, nm, drv)
    except PackError:
        return None
    if invert or len(cover) != 1:
        return None
    return frozenset(cover[0])


def _ce_is_exact(spec, new_cover, cube, name, samples=4096):
    """Does putting ``cube`` on PT4 and ``new_cover`` in the sum leave the
    register's NEXT STATE unchanged?

    Stated once, over next state, rather than as a cover identity — because a
    cover is not the cell's value. The macrocell applies ``invert`` to the sum,
    and a ``toggle`` cell's D is ``sum ⊕ Q`` and ignores ``invert`` entirely, so
    comparing raw covers gets the inverted and toggle cases wrong. (My first
    version did exactly that: it reconstructed ``EN·new + ~EN·Q`` and compared
    covers, which is only right when ``invert`` is clear. That would have
    silently declined valid rewrites and, worse, could have accepted a wrong one
    where the mis-stated formula happened to agree.)

    ``Q`` is a free variable here, not the cell's current value — the identity
    has to hold for BOTH states of the flop, which is what makes "and otherwise
    it holds" a real obligation instead of a coincidence.
    """
    inv = bool(spec.get("invert"))
    toggle = bool(spec.get("toggle"))
    old = [frozenset(t) for t in spec["cover"]]
    new = [frozenset(t) for t in new_cover]

    sigs = sorted({s for t in old + new + [cube] for s, _ in t} | {name})
    full, cols = _sample_columns(0x15CE, len(sigs), samples)
    val = dict(zip(sigs, cols))
    q = val[name]                                  # the flop's own current state
    en = _eval_columns([cube], val, full)

    def nxt(cover):
        raw = _eval_columns(cover, val, full)
        return (raw ^ q) if toggle else (raw ^ full if inv else raw)

    want = nxt(old)                                # enable folded into the cover
    got = (nxt(new) & en) | (q & (full ^ en))      # enable on PT4: else HOLD
    return want == got


def _apply_clock_enables(design, nm, drv, pins):
    """Move each register's enable onto PT4 where that costs fewer macrocells.

    Runs after nodes are collected, because whether an enable literal survives as
    a routable signal is only known then. Returns the number of registers moved.
    """
    net_of = {}
    for net, name in nm.items():
        net_of.setdefault(name, net)
    cells = {**design["outputs"], **design.get("nodes", {})}
    # Signals a product term may read: package pins and anything with a macrocell.
    routable = set(design["inputs"]) | set(design["outputs"]) \
        | set(design.get("nodes", {})) | set(pins)
    moved = 0

    for name, spec in cells.items():
        reg = spec.get("registered")
        if not reg or reg.get("ce") or reg.get("ptclk"):
            continue                    # not registered, done already, or PT4 taken
        cell = drv.get(net_of.get(name))
        if cell is None or cell["type"] not in _DFF_FLAVOURS:
            continue
        _rst, _set, en_net = _dff_controls(cell)
        cube = _ce_cube(en_net, nm, drv)
        if not cube:
            continue
        if any(sig not in routable for sig, _pol in cube):
            continue                    # an enable literal was inlined away
        if any(sig == name for sig, _pol in cube):
            continue                    # an enable reading its own Q is a loop

        try:
            new_cover = _minimize(_cofactor_cube(spec["cover"], cube))
        except PackError:
            continue                    # complement blew up; leave it folded
        if not new_cover:
            continue                    # cofactor collapsed to 0 — never toggles

        # THE OBLIGATION, stated over NEXT STATE and checked against the
        # ORIGINAL cover — one identity covering plain, inverted and toggle
        # cells alike, rather than a per-case reconstruction.
        if not _ce_is_exact(spec, new_cover, cube, name):
            continue

        # Does it pay? PT4 leaves the sum, so this cell's capacity drops by one.
        cap_now = _own_terms(spec)
        before = 1 + _expanders(len(spec["cover"]), cap_now)
        after = 1 + _expanders(len(new_cover), cap_now - 1)
        if after > before:
            continue                    # would COST a macrocell
        if after == before and len(new_cover) >= len(spec["cover"]):
            continue                    # no gain; keep the simpler cell

        spec["cover"] = [list(t) for t in new_cover]
        reg["ce"] = {"term": sorted(cube)}
        moved += 1

    return moved


def _cofactor_cube(cover, cube):
    """The cover under every literal of ``cube`` true."""
    out = [frozenset(t) for t in cover]
    for sig, pol in cube:
        out = _cofactor(out, sig, pol)
    return _absorb(out)


def publish_foldback(design, name, literals):
    """Publish the OR of ``literals`` as one foldback literal, and fold it into
    every group of terms that spells that OR out.

    ``literals`` are ``(signal, 'P'|'N')``; the publisher's PT1 gets their
    negations, so the column — and therefore the literal ``(name, 'P')`` readers
    carry — is exactly ``OR(literals)``.

    A group is a set of terms differing only in which of the literals they carry:
    ``base·s1 + base·s2 + … + base·sk`` collapses to ``base·name``. **Every**
    literal must be present for that base, or the rewrite would widen the cover
    (`base·(s1+s2)` covers points `base·s1 + base·s2` does not).

    Returns the number of product terms removed.
    """
    literals = sorted(set(literals))
    if len(literals) < 2:
        raise PackError("a foldback OR needs at least two literals")
    if any((s, _flip(p)) in set(literals) for s, p in literals):
        raise PackError(f"foldback {name}: OR of a signal and its complement is 1")
    want, lit = frozenset(literals), (name, "P")
    saved = 0

    def rewrite(cover):
        nonlocal saved
        terms = [frozenset(tuple(x) for x in t) for t in cover]
        groups = {}
        for t in terms:
            for l in sorted(t & want):
                groups.setdefault(t - {l}, set()).add(l)
        folded, drop = [], set()
        # sorted(): `groups` is keyed by FROZENSETS, so its insertion order --
        # and therefore the order folded terms are appended to the cover below --
        # was Python-hash dependent. The cover order decides which product-term
        # ROW each term lands on (`solver.build_cell`), so two runs of the same
        # design would emit the same logic on different PT rows: a different
        # fusemap from identical input. The sum is commutative, so nothing is
        # WRONG, which is exactly why it would go unnoticed.
        for base, present in sorted(groups.items(), key=lambda kv: _cube_key(kv[0])):
            if not want <= present:
                continue                       # not the whole OR: rewriting widens
            # A base may carry MORE literals than the OR we are publishing; those
            # terms stay as they are. Folding a subset is still exact:
            # base·(s1+s2) + base·s3 == base·s1 + base·s2 + base·s3.
            drop |= {base | {l} for l in want}
            folded.append(base | {lit})
            saved += len(want) - 1
        out, seen = [], set()
        for t in [t for t in terms if t not in drop] + folded:
            if t not in seen:
                seen.add(t)
                out.append(sorted(t))
        return out

    for spec in list(design["outputs"].values()) + list(design.get("nodes", {}).values()):
        spec["cover"] = rewrite(spec["cover"])
    design.setdefault("foldbacks", {})[name] = {
        "term": sorted((s, _flip(p)) for s, p in literals)}
    return saved


def _or_groups(cells):
    """``{(cell, base): {literals}}`` — for every product term and every literal in
    it, the other literals form a base, and the literals sharing a base are an OR
    waiting to be published."""
    groups = {}
    for name, spec in cells.items():
        for term in spec["cover"]:
            t = frozenset(tuple(x) for x in term)
            for l in t:
                groups.setdefault((name, t - {l}), set()).add(l)
    return {k: v for k, v in groups.items() if len(v) > 1}


# -- resubstitution: re-derive a cone over a new signal ------------------------
#
# The foldback pass above pattern-matches an OR that is already spelled out in a
# cover. That only finds what flattening happened to leave lying around, worth two
# or three terms a time on `tests/spichip`. Small cones come from being
# *expressed over* signals like "counter is zero" from the start, not rewritten
# into them afterwards.
#
# Resubstitution is that step. Given a candidate signal `g` with definition `D`,
# split the target by Shannon:
#
#     F  =  g·(F restricted to D)  +  ~g·(F restricted to ~D)
#
# and minimise each half **with everything outside its region as don't-care**.
# That is where the collapse comes from: on the half where the counter is nonzero
# the reload logic is unreachable, so it costs nothing, and vice versa. Each half
# is exact on its own region by construction, so the sum is exactly F — the
# rewrite cannot change the function, only its size.
#
# `g` becomes a buried macrocell, so BOTH polarities are free (unlike a foldback,
# which gives only the complement of its cube).


def _irredundant(cover, dc):
    """Drop every cube the rest of the cover (plus the don't-cares) already covers.

    :func:`_absorb` only removes a cube contained in ONE other; after expansion the
    common case is a cube covered by the *union* of its neighbours, and leaving
    those in is what kept resubstitution from ever paying. A cube is redundant when
    it intersects nothing in the complement of everything else — i.e. it holds no
    point of its own.
    """
    cover = list(cover)
    i = 0
    while i < len(cover):
        rest = cover[:i] + cover[i + 1:]
        if not rest:
            break
        try:
            off = _complement(_absorb(rest + [frozenset(t) for t in dc]))
        except PackError:
            i += 1
            continue
        if all(_conflicts(cover[i], o) for o in off):
            cover.pop(i)
        else:
            i += 1
    return cover


def _minimize_with_dc(on, dc):
    """Minimise the cover ``on`` treating ``dc`` as don't-care.

    Same expand/merge loop as :func:`_minimize`, except a cube may grow into the
    don't-care set as well as the on-set: the off-set is ``~(on + dc)``. Cubes only
    ever grow from the original ones, so every on-point stays covered.
    """
    on = _absorb([frozenset(t) for t in on])
    if not on:
        return []
    while True:
        try:
            on = _expand(on, _complement(_absorb(list(on) + [frozenset(t) for t in dc])))
        except PackError:
            pass                               # off-set too wide: merge only
        before = len(on)
        on = _irredundant(_merge_adjacent(on), dc)
        if len(on) == before:
            return on


def _resub_is_exact(old, new, name, definition, samples=4096):
    """Does re-deriving ``old`` over ``name`` preserve the function?

    ``_resub_cover`` had NO verification — it was the one rewrite in the packer
    that shipped on the strength of its own algebra. Every other rewrite here now
    carries an obligation (`_inline_is_exact` for node inlining, `_ce_is_exact`
    for the clock enable) because this repo has twice shipped a cover that was
    "obviously" right and was not: `_collapse_nodes` substituted a node's
    COMPLEMENT for three sessions, and its guard agreed with it because the guard
    shared the defect.

    The obligation is stated the only way that cannot share a defect with the
    rewrite: bind ``name`` to what the design will actually compute for it (the
    definition cover), then compare the two covers as FUNCTIONS over their whole
    shared support. Nothing here re-derives the resubstitution algebra, so it
    cannot agree with a mistake in it.
    """
    d = [frozenset(tuple(x) for x in t) for t in definition]
    sigs = sorted({s for t in list(old) + list(new) + list(d) for s, _ in t}
                  - {name})
    if not sigs:
        return True
    full, cols = _sample_columns(0x5EEDBEEF, len(sigs), samples)
    val = dict(zip(sigs, cols))
    val[name] = _eval_columns(d, val, full)    # the node's real value
    return _eval_columns(new, val, full) == _eval_columns(old, val, full)


def _resub_cover(cover, name, definition):
    """Re-derive ``cover`` over the new signal ``name`` (whose value is
    ``definition``, a cover). Returns the new cover, or None if it is no smaller.
    """
    d = [frozenset(tuple(x) for x in t) for t in definition]
    try:
        not_d = _complement(d)
    except PackError:
        return None
    on = [frozenset(tuple(x) for x in t) for t in cover]
    hi = _minimize_with_dc(on, not_d)          # region where the signal is 1
    lo = _minimize_with_dc(on, d)              # region where it is 0
    out = ([t | {(name, "P")} for t in hi if not any(l[0] == name for l in t)]
           + [t | {(name, "N")} for t in lo if not any(l[0] == name for l in t)])
    out = _absorb(out)
    if len(out) >= len(cover):
        return None
    # THE OBLIGATION. A rewrite that is not checked is a rewrite that is trusted,
    # and trusted rewrites are what put a complement where a cover belonged in
    # `_collapse_nodes`. Refuse rather than ship.
    if not _resub_is_exact(on, out, name, d):
        return None
    return [sorted(t) for t in out]


def _cube_candidates(cells, limit=6):
    """Sub-cubes worth trying as a new signal: the pairwise intersections of the
    product terms in each cover, ranked by how much of the design they appear in.

    A cube that several terms share is the shape a cone is implicitly split on —
    a down-counter's `~q0&~q1&~q2&~q3&~q4` ("the counter is zero") is the intersection of
    a dozen terms — and as a signal it costs one product term and hands back both
    polarities.

    ``limit`` is 6 on measurement, not taste: on `tests/spichip`, 6 / 12 / 40
    candidates a round all converge on the *same* node and the same result, and
    each step up costs two to three times the time.
    """
    seen = {}
    for spec in cells.values():
        terms = [frozenset(tuple(x) for x in t) for t in spec["cover"]]
        for i in range(len(terms)):
            for j in range(i + 1, len(terms)):
                cube = terms[i] & terms[j]
                if len(cube) > 1 and not _conflicts(cube, cube):
                    seen[cube] = seen.get(cube, 0) + 1
    ranked = sorted(seen.items(), key=lambda kv: (-kv[1], -len(kv[0]), _cube_key(kv[0])))
    return [cube for cube, _n in ranked[:limit]]


def _resubstitute(design, max_nodes=12):
    """Introduce shared signals and re-derive the cones over them, greedily.

    Each candidate cube is offered as a buried node; every cell is re-derived
    against it (:func:`_resub_cover`) and the whole design measured. The node costs
    a macrocell, so it is kept only when the cones it collapses pay for it.

    **Expensive: minutes, not seconds.** It depends on :func:`_irredundant` —
    dropping cubes that the *union* of the others already covers is what lets a
    cofactor actually shrink.

    Do not expect it to split a counter on an obvious signal. Measured on the
    divider, hand-picked candidates give nothing:

      * `div_cnt[0]` (12 terms) splits on "counter == 0" into 3 + 9 = **12** — the
        halves are genuinely smaller but each keeps the new literal, so it is
        exactly break-even;
      * fully inlined, every variable transparent: 18→18, 21→19, 31→31, 21→21,
        22→22;
      * stacking shared signals does not rescue it either — `div_cnt[0]` goes
        18 → 19 → 19 → 20 over "counter==0" then each live state.

    What it does find is less obvious than that, which is the argument for
    searching rather than hand-picking.
    """
    import copy

    taken = 0
    while taken < max_nodes:
        base = _mc_demand(design)
        best = None
        for cube in _cube_candidates(_cell_specs(design)):
            name = f"rs${taken}"
            trial = copy.deepcopy(design)
            trial.setdefault("nodes", {})[name] = {
                "cover": [sorted(cube)], "invert": False, "toggle": False,
                "registered": None}
            hit = 0
            for spec in list(trial["outputs"].values()) + list(trial["nodes"].values()):
                # Only the cones that overflow their own sum are worth re-deriving:
                # they are what the node has to pay for, and re-deriving all 60+
                # cells against 40 candidates a round is far too slow.
                if spec is trial["nodes"][name] or len(spec["cover"]) <= _own_terms(spec):
                    continue
                got = _resub_cover(spec["cover"], name, [sorted(cube)])
                if got is not None:
                    spec["cover"], hit = got, hit + 1
            if not hit:
                continue
            demand = _mc_demand(trial)
            key = (demand, _cube_key(cube))
            if demand < base and (best is None or key < best[0]):
                best = (key, trial)
        if best is None:
            return
        design.update(best[1])
        taken += 1


def _pin_block(device=None, package=None):
    """{pin: block} for the package, so the packer can avoid publishing a
    foldback its readers could never share a block for.

    A foldback column is BLOCK-LOCAL: the publisher and every reader must live in
    one block. Pinned outputs have their block fixed by the pin, so an OR read by
    outputs on pins in different blocks is unplaceable no matter what the placer
    does, and the placer could only report `blocks NONE ALLOWED` after the fact.
    Cheaper to not create it.
    """
    try:
        from model import Device
        dev = Device(device or _PART.get("device", "ATF1504AS"),
                     package=package or _PART.get("package", "TQFP44"))
        out = {}
        for pad, pin in dev.pinmap.items():
            m = re.fullmatch(r"M(\d+)", pad)
            if m:
                mc = f"MC{m.group(1)}"
                if mc in dev._d["macrocells"]:
                    out[int(pin)] = dev._d["macrocells"][mc]["block"]
        return out
    except Exception:
        return {}


def _publish_gain(L, groups, cells, caps, target=None):
    """Rank a foldback candidate by what it does to the CASCADE, then by raw terms.

    The old rank was `hits * (|L|-1)` — the most product terms collapsed anywhere.
    That maximises a quantity nobody is short of. What actually costs macrocells is
    a cone exceeding its own sum: every 5 terms over capacity buys a cascade
    expander, and an expander is a whole macrocell. Ranking by raw collapses
    spreads the saving thinly across cones that already fit, so no single cone ever
    drops below capacity and the expanders stay.

    So publishers are spent where they retire an expander.

    Returns ``(expanders retired, excess terms removed, raw collapses)`` — the
    first two aim the search at over-capacity cones, the third keeps the old
    behaviour as the tie-break so nothing that used to pay stops paying.
    """
    per_cell = {}
    for (cell, _base), present in groups.items():
        if L <= present:
            per_cell[cell] = per_cell.get(cell, 0) + (len(L) - 1)
    # Collapses on the cone we are currently trying to get under capacity rank
    # above everything else -- that is the only thing that retires an expander.
    on_target = per_cell.get(target, 0) if target is not None else 0
    exp_gain = excess_gain = raw = 0
    for cell, collapsed in per_cell.items():
        spec = cells.get(cell)
        if spec is None:
            continue
        cap = caps.get(cell, PT_BUDGET)
        before = len(spec["cover"])
        after = max(1, before - collapsed)
        exp_gain += _expanders(before, cap) - _expanders(after, cap)
        excess_gain += max(0, before - cap) - max(0, after - cap)
        raw += collapsed
    return (exp_gain, on_target, excess_gain, raw)


def _fb_candidates(groups):
    """The literal sets offered to the foldback scorer, from `_or_groups` output.

    Always: each group's FULL literal set, plus every PAIR from it.

    Those two alone make every intermediate subset (size 3..k-1) of a k-literal
    group **unreachable** — the scorer cannot choose what is never generated. A
    down-counter's factorization lives entirely in that range: nested prefix cubes
    of 2, 3, 4 and 5 literals.

    ``ATF_FIT_SUBSET_FB=1`` adds them — every subset for groups up to
    ``ATF_FIT_SUBSET_FB_MAX`` literals (default 6), and pairs + nested prefixes in
    sorted order above that (bus literals sort into bit order, the shape a ripple
    carry/borrow chain factors into). Strictly a superset, so it can only widen
    the scorer's choice; the cost is pack time.
    """
    cands = {frozenset(v) for v in groups.values()}
    cands |= {frozenset(p) for v in groups.values()
              for p in combinations(sorted(v), 2)}
    if _SUBSET_FB:
        for v in groups.values():
            s = sorted(v)
            k = len(s)
            if k <= _SUBSET_FB_MAX:
                for r in range(3, k):
                    cands |= {frozenset(c) for c in combinations(s, r)}
            else:
                cands |= {frozenset(s[:r]) for r in range(3, k)}
    return cands


def _extract_dual_foldbacks(design, max_publishers=32):
    """Publish the ORs that pay, keeping the cheapest design seen.

    With ``ATF_FIT_FB_TRIES=N`` (N > 1) the publisher loop runs N times on copies
    of the design -- try 0 is the greedy, try t > 0 picks uniformly among the
    top ``ATF_FIT_FB_JITTER_TOP`` candidates with ``random.Random(t)`` -- and the
    lowest macrocell demand wins, the earliest try on a tie. Each try seeds its
    own generator, so the result depends on neither call order nor what was
    packed before: the same input gives the same design every run.
    """
    if _FB_TRIES <= 1:
        return _extract_dual_foldbacks_once(design, max_publishers, None)
    import copy
    best = None
    for t in range(_FB_TRIES):
        trial = copy.deepcopy(design)
        demand = _extract_dual_foldbacks_once(
            trial, max_publishers, random.Random(t) if t else None)
        if best is None or demand < best[0]:
            best = (demand, trial)
    demand, trial = best
    design["outputs"] = trial["outputs"]
    design["nodes"] = trial.get("nodes", {})
    design["foldbacks"] = trial.get("foldbacks", {})
    return demand


def _extract_dual_foldbacks_once(design, max_publishers, rng):
    """One pass of the publisher loop: greedy when ``rng`` is None, else each
    round picks among the top candidates with ``rng``.

    Candidates are the literal sets that appear as an OR somewhere (and their
    pairwise subsets, so a two-literal OR shared by many cones can beat a wide one
    used once). A candidate collapses `|L|-1` terms at every base whose literal set
    contains it — one publisher can serve bases in several cones at once, which is
    what makes it worth a macrocell.
    """
    import copy

    best, best_demand = copy.deepcopy(design), _mc_demand(design)
    for n in range(max_publishers):
        cells = _cell_specs(design)
        caps = {k: _own_terms(sp) for k, sp in cells.items()}
        # AIM AT ONE CONE AT A TIME. A cascade expander is bought by a single cone
        # exceeding its own sum, and it is only retired when THAT cone drops back
        # under capacity -- no individual publisher does that, so a greedy ranked
        # on total collapses spreads the saving over cones that already fit and
        # never retires anything (on `tests/spichip` it made `div_cnt` WIDER).
        # Concentrate successive publishers on the worst offender instead:
        # factor its carry chain rather than shaving terms at large.
        over = [(len(sp["cover"]) - caps[k], k) for k, sp in cells.items()
                if len(sp["cover"]) > caps[k]]
        # WORST offender first (on `tests/spichip` it beats cheapest-first by a
        # macrocell). The widest cone is the one that needs the most successive publishers, so it has to
        # be started while the shared cubes are still intact -- collapsing the
        # narrow cones first rewrites the covers the wide one would have shared.
        target = max(over)[1] if over else None
        groups = _or_groups(cells)
        if not groups:
            break
        cands = _fb_candidates(groups)
        pin_block = _pin_block()
        out_pin = {n: sp.get("pin") for n, sp in design["outputs"].items()}
        scored = []
        published = set(design.get("foldbacks", {}))
        for L in cands:
            # NESTED PUBLISH — refused by DEFAULT, and this is a measured
            # choice, not a limitation. `solver.py` handles nesting correctly
            # (`fb_sources` skips foldback literals; `readers_of` couples the
            # publisher into the inner column's block), so the capability works
            # -- it is just far too expensive to take: on `tests/sharecnt` it
            # turns a five-minute fit into a timeout with no bitstream. The
            # co-location constraint removes placement freedom in the phase that
            # is already the bottleneck (routing refutations). Set
            # ATF_FIT_NEST=1 to allow it.
            if not _NEST and any(s in published for s, _p in L):
                continue
            readers = {cell for (cell, _base), present in groups.items()
                       if L <= present}
            blocks = {pin_block.get(out_pin.get(r)) for r in readers
                      if out_pin.get(r) is not None}
            blocks.discard(None)
            if len(blocks) > 1 and not (_FB_SPAN and n >= _FB_SPAN_AFTER):
                # Not a FABRIC limit: the constructive placer installs one
                # publisher copy per reading block (`F`/`FB_2_F`/`FB_3_F`;
                # `tests/fbrep`). But the Z3 model forces a publisher and every
                # reader of it into ONE block, so under that placer a spanning
                # column really is UNSAT. Hence `_FB_SPAN` below, which needs the
                # constructive placer to mean anything.
                continue                   # z3 placer: publisher+readers co-located
            hits = sum(1 for present in groups.values() if L <= present)
            if hits:
                scored.append((_publish_gain(L, groups, cells, caps, target),
                               sorted(_cube_key(frozenset(L))), L))
        if not scored:
            break
        pick = rng if rng is not None else _FB_RNG
        if pick is None:
            saved_est, _key, L = max(scored, key=lambda x: (x[0], x[1]))
        else:
            ranked = sorted(scored, key=lambda x: (x[0], x[1]), reverse=True)
            saved_est, _key, L = pick.choice(ranked[:_FB_JITTER_TOP])
        if saved_est[-1] < 1:
            break                              # collapses nothing
        # A publisher rides on a spare PT1, so a single collapsed term can pay;
        # `_mc_demand` has the final say — the loop only keeps a publish that
        # lowers it.
        name = f"fb${n}"
        if publish_foldback(design, name, L) < 1:
            break
        demand = _mc_demand(design)
        if demand < best_demand:
            best, best_demand = copy.deepcopy(design), demand
    design["outputs"] = best["outputs"]
    design["nodes"] = best.get("nodes", {})
    design["foldbacks"] = best.get("foldbacks", {})
    return best_demand


def _withdraw_free_cuts(design):
    """Give back a buried cell whose cut has stopped paying for itself.

    :func:`_search_cuts` is purely **additive** — each round scores the nets
    inside overflowing cones and takes the best one, and a cut once taken is never
    reconsidered. That is fine while it is paying, but the factoring passes that
    run afterwards rewrite the very covers the cut was justified by, and a cut
    can end up buying nothing at all.

    A buried combinational cell holding a **single product term** is the case
    where withdrawal is mechanical, because both faces of the cell are cheap to
    serve in place:

    * the face equal to the **cube**: substitute the cube's literals into the
      reading term — one term, just wider;
    * the face equal to the cube's **complement** (an OR): exactly what a
      foldback column carries. With ``ATF_FIT_WFC_DUAL=1`` the cube is
      published on a PT1 and those readers swap one literal for another — no
      distribution: no cube-shaped helper cell, just an inline cube plus a free
      dual column.

    Which face is which follows ``invert``: a plain cell's VALUE is its cover
    (positive readers inline, negated readers take the column); an ``invert``
    cell's value is the complement (positive readers take the column, negated
    readers inline). ``toggle`` covers are ``S`` in ``D = S ⊕ Q`` — not the
    value at all — and stay excluded. Without the flag only the inline face is
    served, and a cell with any complement-face reader is left alone.

    A published column is block-local: every column reader must share the
    publisher's block, and the solver has no replication yet. Candidates are
    tried fewest-column-reader-cells first so the placeable ones go first.

    Each withdrawal is kept only if :func:`_mc_demand` strictly drops — the
    same function prices the new publisher's hosting, so a withdrawal whose
    column cannot ride a spare PT1 reverts. A candidate that does not pay is
    set aside and the next one is tried.
    """
    import copy

    dual = bool(os.environ.get("ATF_FIT_WFC_DUAL"))

    def side_terms(spec):
        """The product terms of this cell that are NOT in its cover."""
        out = []
        if spec.get("oe"):
            out.append(spec["oe"])
        ce = (spec.get("registered") or {}).get("ce")
        if ce:
            out.append(ce["term"])
        return out

    def fresh_fb(cells):
        """A fb$N name colliding with no column, cell or literal in the design."""
        used = set(design.get("foldbacks", {})) | set(cells)
        for sp in cells.values():
            for t in list(sp["cover"]) + side_terms(sp):
                used.update(s for s, _p in (tuple(l) for l in t))
        i = 0
        while f"fb${i}" in used:
            i += 1
        return f"fb${i}"

    withdrawn, rejected = [], set()
    while True:
        cells = _cell_specs(design)
        # A cover is NOT the only place a signal is referenced. `oe` is a
        # product term on PT5, `registered['ce']['term']` one on PT4
        # (`_apply_clock_enables` moves the enable there and takes it OUT of the
        # cover), `async_set['sig']` is a bare signal, and a foldback publisher
        # carries its own cube. Withdrawing a cell still named by any of those
        # leaves a dangling reference that a simulator reads as 0 — a clock
        # enable that never asserts, a register that holds forever.
        # Substituting into the oe/ce CUBES is exact (a cube inside a cube is
        # still one product term); publisher cubes and async_set stay refused.
        # Recomputed every round: a dual withdrawal registers a new publisher,
        # and its cube blocks those signals from later withdrawal.
        blocked = set()
        for spec in design.get("foldbacks", {}).values():
            blocked.update(s for s, _p in spec["term"])
        for spec in cells.values():
            reg = spec.get("registered") or {}
            if reg.get("async_set"):
                blocked.add(reg["async_set"]["sig"])
            if reg.get("ptclk"):        # a PT4 clock names its cell bare, too
                blocked.add(reg["ptclk"]["sig"])

        cands = []
        for name, spec in sorted(design.get("nodes", {}).items()):
            if spec.get("registered") or spec.get("pin") is not None:
                continue
            # A cell's VALUE is the complement of its cover when `invert` is
            # set (`ref_sim`: `out = cover_value(...); if invert: out ^= 1`),
            # and a toggle cell's cover is `S` in `D = S ⊕ Q`, not the value at
            # all. So the cube face is the value on a plain cell, the value's
            # complement on an invert cell, and nonexistent on a toggle cell.
            if spec.get("toggle"):
                continue
            if spec.get("invert") and not dual:
                continue            # value is ~cover: only a column serves it
            if len(spec["cover"]) != 1 or name in rejected or name in blocked:
                continue
            inl = (name, "N" if spec.get("invert") else "P")
            col = (name, _flip(inl[1]))
            col_cells = readers = 0
            for c, sp in cells.items():
                if c == name:
                    continue
                terms = [{tuple(l) for l in t}
                         for t in list(sp["cover"]) + side_terms(sp)]
                if any(inl in t or col in t for t in terms):
                    readers += 1
                if any(col in t for t in terms):
                    col_cells += 1
            if not readers:
                continue
            if col_cells and not dual:
                continue            # complement-face reader needs the column
            cands.append((col_cells, name,
                          [tuple(l) for l in spec["cover"][0]], inl, col))
        if not cands:
            break
        # Fewest column-reading cells first: a column is block-local and the
        # solver has no replication, so the least-constrained placement leads.
        col_cells, name, cube, inl, col = min(cands)
        before = copy.deepcopy(design)
        fb = fresh_fb(cells) if col_cells else None
        for sp in _cell_specs(design).values():
            for side in side_terms(sp):         # PT5 output-enable, PT4 enable
                t = {tuple(l) for l in side}
                if inl in t or col in t:
                    if inl in t:
                        t = (t - {inl}) | set(cube)
                    if col in t:
                        t = (t - {col}) | {(fb, "P")}
                    side[:] = sorted(t)
            cover, seen = [], set()
            for term in sp["cover"]:
                t = {tuple(l) for l in term}
                if inl in t:
                    t = (t - {inl}) | set(cube)
                    if any((s, _flip(p)) in t for s, p in t):
                        continue            # cube contradicts the term: it is 0
                if col in t:
                    t = (t - {col}) | {(fb, "P")}
                key = frozenset(t)
                if key in seen:
                    continue                # substitution made it a duplicate
                seen.add(key)
                cover.append(sorted(t))
            sp["cover"] = cover
        design["nodes"].pop(name, None)
        if fb:
            design.setdefault("foldbacks", {})[fb] = {"term": sorted(cube)}
        if _mc_demand(design) >= _mc_demand(before):
            design.clear()
            design.update(before)
            rejected.add(name)          # not paying; try the next candidate
            continue
        withdrawn.append(name)
    return withdrawn


def _pin_attrs(sig, attrs, pins_path):
    """Validate a pin row's attributes; unknown or unimplementable ones RAISE.

    Silence is the failure mode being fixed here, so every branch names the
    signal, the attribute and the file.
    """
    for a in attrs:
        if a in PIN_ATTR_FIELD:
            continue
        if a in PIN_ATTR_NO_FUSE:
            raise PackError(f"{sig}: attribute `{a}` cannot be honoured on this "
                            f"device -- {PIN_ATTR_NO_FUSE[a]} ({pins_path})")
        raise PackError(f"{sig}: unknown pin attribute `{a}` in {pins_path}; "
                        f"known: {', '.join(sorted(PIN_ATTR_FIELD))}")
    return list(attrs)


def parse_device_options(path):
    """``.pins`` ``set <option> <value>`` lines → ``{option: value}``.

    Every option is honoured, mapped to a packer decision, or REFUSED BY NAME
    with the reason (`model.DEVICE_OPTION_*`): a `set` line is never dropped.

    Kept separate from :func:`parse_pins` rather than folded into it because that
    function's return shape is `{signal: ...}` and several callers iterate it —
    a `set` row is not a signal and has no business appearing there.
    """
    opts = {}
    for opt, val in _spec(path).options.items():
        for key in ((opt, val), (opt, None)):
            if key in DEVICE_OPTION_REFUSED:
                raise PackError(f"`set {opt} {val}` is not supported by this "
                                f"fitter -- {DEVICE_OPTION_REFUSED[key]} "
                                f"({path})")
        # `security` is honoured, but not as a fuse: it is the JEDEC `G`
        # field, written by `fit.py` via `jesd.write_jed` (`G1`), and changes no
        # fuse. `optimize`/`jtag` are accepted only at the value this
        # fitter can actually deliver; the other value is refused above.
        known = (set(DEVICE_OPTION_FIELD) | DEVICE_OPTION_PACKER
                 | {"optimize", "jtag", "security"})
        if opt not in known:
            raise PackError(f"unknown device option `{opt}` in {path}; "
                            f"known: {', '.join(sorted(known))}")
        if val not in ("on", "off"):
            raise PackError(f"`set {opt}` takes on|off; got {val!r} ({path})")
        opts[opt] = val
    return opts


def _check_option_pins(opts, pins, path):
    """PD1/PD2 take a package pin away from the user; refuse to place on it.

    `set pd1 on` turns pin 5 into the power-down input. A design that also placed a signal there would be asking for the
    pad twice, and the failure would show up as behaviour, not as an error.
    """
    for opt, pin in PD_PIN.items():
        if opts.get(opt) != "on":
            continue
        # A `test` row is a FIXTURE column, not a placement — the pad is
        # drivable by the tester and reserved to the fitter at the same time,
        # which is the whole reason the role exists. It never reaches placement, so it is not a clash.
        clash = [s for s, row in pins.items()
                 if row.get("pin") == pin and row.get("role") != "test"]
        if clash:
            raise PackError(f"`set {opt} on` claims pin {pin} as the power-down "
                            f"input, but {', '.join(sorted(clash))} is placed "
                            f"there ({path})")


def _spec(path):
    """The `.pins`, through the ONE parser (`synth/atf15xx/pinsfile.py`).

    Shared with `pinspec.py` and `logicic.py`, so a `board <name>` line means the
    same pin to the fitter and to the socket test. `PinsError` is re-raised as `PackError` so a caller still
    sees one exception type from this module.
    """
    try:
        return pinsfile.load(path)
    except pinsfile.PinsError as e:
        raise PackError(str(e))


def parse_pins(path):
    """``.pins`` → ``{signal: {'pin': int|None, 'role': str, 'attrs': [str]}}``.

    Attributes (column 4 onward) are parsed, carried to `assemble`, and anything
    unimplementable is REJECTED BY NAME, never ignored: a push-pull driver where
    the design asked for open-drain is, on a wired-OR node, a short.
    """
    return {r.signal: {"pin": r.pin, "role": r.role,
                       "attrs": _pin_attrs(r.signal, r.attrs, path)}
            for r in _spec(path).rows}


def _pins_row(pins, pn, i, width, pins_path):
    """Locate the ``.pins`` row for bit *i* of port *pn*.

    A one-bit port (``width == 1``: a scalar, or a ``[0:0]`` vector) is named
    ``pn`` or ``pn[0]``. A bus bit is named either
    ``pn[i]`` (bracket, the canonical convention) or ``pn_i`` (flat underscore,
    as ``breakout_test.pins`` uses); either form addresses RTL bit *i* — the
    ``$sop`` netlist carries the RTL bit index directly (``p["bits"][i]`` is
    ``pn[i]``), so there is no EDIF MSB-first reversal to undo here.
    """
    names = [pn, f"{pn}[0]"] if width == 1 else [f"{pn}[{i}]", f"{pn}_{i}"]
    for name in names:
        if name in pins:
            return pins[name]
    raise PackError(f"port bit {names[0]} missing from {pins_path}")


# -- shared-node cut selection ------------------------------------------------
#
# `abc` builds each cone as a tree, and one of its internal nets is often read by
# many cones at once — `tests/spichip`'s `div_zero & state==2` is read 23 times.
# Inlining such a net copies its whole cover into every reader, and because the
# copies then distribute against the readers' own terms the cost is
# multiplicative: its
# five clock-divider bits blow up to 18-31 product terms each, and a 31-term cone
# costs seven macrocells of cascade chain.
#
# The alternative is to CUT the net — give it a macrocell of its own (a buried
# combinational node, `test/test_buriedcomb.py`) and let every reader spend a
# single literal on its feedback. That trades one macrocell for all the duplicated
# terms. It is not always a win: a node read twice, or one that is a single narrow
# cube, costs more macrocell than it saves, so the choice is made by measurement —
# pack the design both ways and keep the cut only if the macrocell demand drops.

PT_BUDGET = 5                  # product terms one macrocell's sum can hold


# -- technology mapping: choosing which nets become macrocells -----------------
#
# `abc -sop` hands us a MULTI-LEVEL network whose nodes are already macrocell-
# shaped — `tests/spichip` arrives as 136 internal `$sop` nodes and not one is wider than
# seven product terms. A macrocell holds one sum of at most five of them (literals
# are nearly free: ~40 per term), so the packer's real job is a **covering**
# problem: pick which internal nets become macrocells of their own and let the
# rest be inlined into whoever reads them.
#
# Both extremes are bad and they bracket the answer:
#
#   * inline everything  — one cell per register and per output pin, but the
#     inlining is MULTIPLICATIVE (a cone that is a product of sums explodes), so
#     `tests/spichip`'s five divider bits become 13-20-term cones needing 12 cascade
#     expanders: 98 macrocells;
#   * keep everything     — every cone is tiny, but 136 extra cells: 153.
#
# So the mapper searches between them. It is cone-directed: only a cell that
# OVERFLOWS its own sum needs help, so each round looks at the nets inside those
# cones, scores each as a cut, and takes the best. Scoring is incremental — a cut
# at `n` can only change cells whose cone contains `n` — which is what makes
# evaluating every candidate in a cone affordable.


def _cone_nets(net, drv, boundary, skip=None):
    """The internal combinational nets a cell's cone passes through: everything
    reachable from ``net`` through ``$sop``/``$_NOT_`` drivers, stopping at
    registers, primary inputs and the current cut set (``boundary``)."""
    seen, out, todo = set(), set(), [net]
    while todo:
        b = todo.pop()
        if b in seen:
            continue
        seen.add(b)
        if b != net and b != skip and b in boundary:
            continue                                   # a cut / port: cone ends
        cell = drv.get(b)
        if cell is None or cell["type"] not in ("$sop", "$_NOT_", "$not"):
            continue                                   # register Q or input pad
        if b != net:
            out.add(b)
        todo.extend(x for x in cell["connections"]["A"] if isinstance(x, int))
    return out


def _map_roots(mod, nm, drv, pins, pins_path, fanout):
    """The nets that MUST become macrocells, with the product terms each may hold:
    every output pin's data cone and every register's D cone. Their count is the
    floor on the design's macrocell demand."""
    roots = []
    for pn, p in mod["ports"].items():
        if p["direction"] not in ("output", "inout"):
            continue
        for i, bit in enumerate(p["bits"]):
            if not isinstance(bit, int):
                # A constant-driven pad (`assign z = 1'b0;`). It still costs a
                # macrocell -- the pad needs a driver -- but it has no cone, so
                # there is no net to root. The count here is only the cut search's
                # cost model; `_pack` places the pin regardless.
                continue
            data_net, oe, _oecone, _clk, _rst, set_net, _dff = _output_cone(
                mod, bit, nm, drv, fanout)
            # A GOE-carried enable costs this cell NOTHING: `oe_mux=GOEn` leaves
            # PT5 in the sum. Only a PT5 enable narrows the cover.
            cap = PT_BUDGET - (1 if (oe or set_net is not None) else 0)
            roots.append((data_net, cap, _dff))
    for cell in mod["cells"].values():
        if cell["type"].startswith(("$_DFF", "$_SDFF", "$dff")):
            d = cell["connections"]["D"][0]
            if isinstance(d, int) and not any(r[0] == d for r in roots):
                # PT4/PT5 may be spent on a product-term clock or an async set.
                roots.append((d, PT_BUDGET - 1, cell))
    return roots


def _shared_nets(mod, nm, drv, fanout):
    """Internal combinational nets read in more than one place, widest fan-out
    first — the cuts most likely to pay, since one macrocell then serves several
    readers instead of being duplicated into each."""
    ports = set()
    for p in mod["ports"].values():
        ports.update(b for b in p["bits"] if isinstance(b, int))
    cand = [net for net, cell in drv.items()
            if cell["type"] == "$sop" and net not in ports
            and fanout.get(net, 0) > 1 and nm.get(net) is not None]
    cand.sort(key=lambda n: (-fanout[n], nm[n]))
    return cand


class _MapCost:
    """Macrocell demand of a cut set, evaluated cone by cone (and cached).

    A deliberately cheap model of :func:`_mc_demand`: it flattens each cell's cone
    — taking the XOR self-toggle when that is narrower, as the real packer does —
    and charges one macrocell plus its cascade expanders, skipping the pin
    bookkeeping. It only has to RANK cut sets; the design that comes out is always
    built and measured for real afterwards.
    """

    def __init__(self, nm, drv, ports, roots):
        self._nm, self._drv, self._ports, self._roots = nm, drv, ports, roots
        self._cache = {}

    def size(self, flat, key, net, dff):
        """Product terms the cell rooted at ``net`` needs, under cut set ``key``.

        NB the cache is keyed on the CUT SET, not on the flattener object: a
        flattener is a temporary, and CPython reuses the address of a freed one,
        so an ``id()`` key silently returns another cut set's answer.
        """
        if (key, net) not in self._cache:
            try:
                cover, _inv, _tog = _choose_encoding_1(
                    flat, net, dff, self._nm, self._drv,
                    {"clock_pin": None} if dff else None, f"net {net}")
                n = len(cover)
            except PackError:
                n = MAX_FLAT_TERMS                     # unflattenable: worst case
            self._cache[(key, net)] = n
        return self._cache[(key, net)]

    def flattener(self, cuts):
        return _Flattener(self._nm, self._drv, self._ports | frozenset(cuts))

    def rows(self, cuts):
        """``[(net, cap, dff, terms)]`` — one row per macrocell the cut set
        implies: every root, plus a cell for each cut net."""
        key = frozenset(cuts)
        flat = self.flattener(key)
        out = [(net, cap, dff, self.size(flat, key, net, dff))
               for net, cap, dff in self._roots]
        out += [(net, PT_BUDGET, None, self.size(flat, key, net, None))
                for net in sorted(key)]
        return out

    @staticmethod
    def score(rows):
        """``(macrocell demand, excess product terms)``.

        Demand is the real objective, but on its own it has no gradient: the first
        cut into a twenty-term cone costs a macrocell and saves no cascade
        expander, so a greedy on demand alone never takes the first step. Excess —
        how far the cones overflow their sums — falls with every useful cut, so the
        search descends on that and keeps the lowest-demand point it passes.
        """
        demand = sum(1 + _expanders(n, cap) for _net, cap, _dff, n in rows)
        excess = sum(max(0, n - cap) for _net, cap, _dff, n in rows)
        return demand, excess


def _search_cuts(mod, nm, drv, pins, pins_path, fanout, seed=(), budget=None):
    """Choose the cut set: which internal nets become macrocells of their own.

    Cone-directed greedy. Each round looks at the cells that overflow their own
    sum, gathers the internal nets inside those cones, scores each as a cut and
    takes the best. Scoring is **incremental**: a cut at `n` can only change cells
    whose cone contains `n`, so every other row keeps the size it already had —
    which is what makes evaluating every candidate in a cone affordable.

    Returns the whole descent as ``[(cut set, model demand)]``, cheapest first.
    The last point is not the best one — driving the excess to zero costs more in
    new cells than it saves in cascade expanders — and neither is the model's own
    minimum, because the model does not see the factoring pass that runs after.
    :func:`pack` re-scores the best few for real.
    """
    ports = set()
    for p in mod["ports"].values():
        ports.update(b for b in p["bits"] if isinstance(b, int))
    cost = _MapCost(nm, drv, ports, _map_roots(mod, nm, drv, pins, pins_path,
                                               fanout))
    cuts = frozenset(seed)
    rows = cost.rows(cuts)
    demand, excess = cost.score(rows)
    trajectory = [(cuts, demand)]
    beam = [(cuts, rows, demand, excess)]
    seen = {cuts}
    while beam:
        nxt = []
        for cuts_b, rows_b, demand_b, excess_b in beam:
            if not excess_b or (budget is not None and len(cuts_b) >= budget):
                continue
            boundary = ports | cuts_b
            cone = {net: _cone_nets(net, drv, boundary, skip=net)
                    for net, _cap, _dff, _n in rows_b}
            candidates = set()
            for net, cap, _dff, n in rows_b:
                if n > cap:
                    candidates |= cone[net]
            candidates = {c for c in candidates - cuts_b
                          if drv[c]["type"] == "$sop" and nm.get(c) is not None}
            scored = []
            for c in sorted(candidates):
                key = frozenset(cuts_b | {c})
                flat = cost.flattener(key)
                trial = [(net, cap, dff,
                          cost.size(flat, key, net, dff) if c in cone[net] else n)
                         for net, cap, dff, n in rows_b]
                trial.append((c, PT_BUDGET, None, cost.size(flat, key, c, None)))
                d, e = cost.score(trial)
                # Strict progress on the excess, or the same excess for fewer
                # macrocells; ties to the widest fan-out, since one macrocell
                # serving many readers beats one serving a single reader.
                rank = (e, d, -fanout.get(c, 0), nm[c])
                if (e, d) < (excess_b, demand_b):
                    scored.append((rank, key, trial, d, e))
            scored.sort(key=lambda s: s[0])
            for _rank, key, trial, d, e in scored[:_CUT_BEAM]:
                if key in seen:
                    continue
                seen.add(key)
                nxt.append((key, trial, d, e))
                trajectory.append((key, d))
        # standard beam: carry the most promising states into the next round
        nxt.sort(key=lambda s: (s[3], s[2], len(s[0])))
        beam = nxt[:_CUT_BEAM]
    trajectory.sort(key=lambda t: (t[1], len(t[0])))
    return trajectory


def _own_terms(spec):
    """Product terms this cell's own sum may hold — PT5 spent on an output enable
    or an async set, and PT4 spent on a product-term clock **or a clock enable**,
    are not available to it. Mirrors ``solver._own_capacity``."""
    reg = spec.get("registered") or {}
    cap = PT_BUDGET
    if spec.get("oe") or reg.get("async_set"):
        cap -= 1
    if reg.get("ptclk") or reg.get("ce"):
        cap -= 1                        # PT4: a PT clock or a clock enable
    return cap


def _expanders(n_terms, capacity):
    """Cascade expanders a cover of ``n_terms`` needs (``solver._expanders_needed``)."""
    return 0 if n_terms <= capacity else -(-(n_terms - capacity) // PT_BUDGET)


def _can_host_foldback(spec):
    """Whether this cell has a spare product term to publish a foldback from.
    Mirrors ``solver.can_host_foldback`` — a publisher spends PT1, so a cell using
    strictly fewer terms than its capacity carries one for free."""
    cap = _own_terms(spec)
    n = len(spec["cover"])
    return n < cap and _expanders(n, cap) == 0


def _mc_demand(design):
    """Macrocells this design would need: one per cell plus its cascade expanders,
    plus any foldback publisher that could not ride along on an existing cell.

    Mirrors the solver's own pre-check, so the packer optimizes exactly what the
    placer is bound by. **A publisher is usually free**: it spends only the PT1 of
    a cell that had a spare row (a cell may publish while driving a pad).
    Charging one macrocell each would make every worthwhile OR look like a loss.
    """
    cells = (list(design["outputs"].values())
             + list(design.get("nodes", {}).values()))
    hosts = sum(1 for spec in cells if _can_host_foldback(spec))
    return (sum(1 + _expanders(len(spec["cover"]), _own_terms(spec))
                for spec in cells)
            + max(0, len(design.get("foldbacks", {})) - hosts))


def _resolve_cuts(spec, nm, drv):
    """Resolve a comma/space separated list of NET NAMES into a cut set.

    Names, not net numbers: a bit number is an artefact of the yosys run, while
    the name is what appears in placements, errors and every log this project
    keeps. Only nets the search itself could have taken are accepted — a named
    `$sop` — so a forced set is always one the search could reach, and a typo
    fails here rather than surfacing as a confusing error deeper in.
    """
    by_name = {}
    for bit, name in nm.items():
        by_name.setdefault(name, []).append(bit)
    cuts, bad = set(), []
    for tok in re.split(r"[,\s]+", spec.strip()):
        if not tok:
            continue
        bits = by_name.get(tok)
        if not bits:
            bad.append("%s: no such net" % tok)
        elif len(bits) > 1:
            bad.append("%s: ambiguous, names %d nets" % (tok, len(bits)))
        elif drv.get(bits[0], {}).get("type") != "$sop":
            bad.append("%s: not a $sop net, the search could never cut it" % tok)
        else:
            cuts.add(bits[0])
    if bad:
        raise PackError("ATF_FIT_CUTS: " + "; ".join(bad))
    return frozenset(cuts)


def _shared_net_owners(mod):
    """``{net bit: (port, index)}`` for nets that TWO OR MORE ports land on.

    `assign LED1 = IOP;` leaves a single net carrying both names, one of them an
    `inout` with its own pin. Keyed by the NET name, the
    second port would silently overwrite the first and the losing pin would never
    be driven (`tests/dk3io`). It takes a DIRECT pad-to-pad copy: `designs/io1`
    has `y = ~p`, so its two nets differ.

    The owner is the `inout` side, which carries the output enable; every other
    port on that net becomes an ordinary pad whose cover reads the owner back
    through the array, as any other reader would. Both are then keyed by PORT
    name, because the net name belongs to only one of them.
    """
    claims = {}
    for pn, p in mod["ports"].items():
        if p["direction"] in ("output", "inout"):
            for i, bit in enumerate(p["bits"]):
                if isinstance(bit, int):
                    claims.setdefault(bit, []).append((pn, i, p["direction"]))
    owners = {}
    for bit, c in claims.items():
        if len(c) > 1:
            inouts = [x for x in c if x[2] == "inout"]
            owners[bit] = (inouts or c)[0][:2]
    return owners


def _const_output(bit, pn, i, width, direction, row, pins_path):
    """An output port tied straight to a constant -> an output entry with NO
    product terms.

    Yosys does not give such a port a driver, or even a net: the port's bit list
    carries the literal string ``"0"`` or ``"1"``. A spare strobe held low,
    an unused pin tied off, and a bus bit that folds to a constant all land here.

    The macrocell realizes it with no product terms at all: the sum of an empty
    cover is 0, and the XOR invert turns that into 1. It costs a macrocell (the
    pad needs a driver) and zero product terms.

    `x` and `z` are refused by name rather than guessed at. A `z` output is a
    permanently disabled driver, which is a real thing the fabric can do but is
    an OE question, not a cover one; an `x` is a don't-care the RTL never pinned
    down.
    """
    if bit not in ("0", "1"):
        raise PackError(
            f"output {pn} is tied to constant {bit!r}, which is not 0 or 1.\n"
            f"        A 'z' pad (permanently disabled driver) and an 'x' "
            f"(don't-care) are both refused rather than guessed at.")
    if direction != "output":
        raise PackError(
            f"{direction} {pn} is tied to constant {bit!r}. A bidirectional pad "
            f"driven by a constant has no output enable to derive; declare it "
            f"`out` in {pins_path} if that is what you mean.")
    return {"pin": row["pin"], "cover": [], "invert": (bit == "1"),
            "toggle": False, "registered": None, "oe": None,
            "attrs": row.get("attrs", [])}


def _check_clock_polarity(design):
    """Refuse a design that wants BOTH edges of ONE global clock net.

    The falling edge is a single fuse on the NET (``globals.GCLK*.invert``), so it
    applies to every register that net clocks. Mixed polarity on one net is
    therefore not expressible -- and it has to be a NAMED refusal, because the
    assembler writes that fuse once per registered macrocell and the last one
    would quietly win, giving a bitstream that fits, verifies and is wrong on
    half its registers.

    Two different clock PINS with different edges is fine: they are different
    nets with their own fuses.
    """
    edges = {}
    for kind, table in (("output", design.get("outputs", {})),
                        ("node", design.get("nodes", {}))):
        for name, spec in table.items():
            r = spec.get("registered")
            if not r or "clock_pin" not in r:
                continue
            edge = "negedge" if r.get("clock_invert") else "posedge"
            edges.setdefault(r["clock_pin"], {}).setdefault(edge, []).append(
                f"{kind} {name}")
    for pin, by_edge in sorted(edges.items()):
        if len(by_edge) > 1:
            detail = "; ".join(f"{e} on {', '.join(sorted(w))}"
                               for e, w in sorted(by_edge.items()))
            raise PackError(
                f"clock pin {pin} is used on BOTH edges -- {detail}.\n"
                "        The falling edge is ONE fuse on the global clock net, so "
                "it applies to every register that net clocks; mixed polarity on "
                "one net cannot be expressed. Use a second clock pin (35, 37 or "
                "40) for the other edge.")


def pack(netlist_path, pins_path, device="ATF1504AS", package="TQFP44"):
    """Return a ``solver.place_and_route`` design dict for ``netlist_path``.

    :func:`_search_cuts` first maps the netlist onto macrocells — which internal
    nets get one of their own and which are inlined into their readers — then the
    design is built at that cut set and the factoring pass runs over the result.
    """
    _, mod = load_netlist(netlist_path)
    nm = _net_names(mod)
    drv = _drivers(mod)
    pins = parse_pins(pins_path)
    # Device options are per-RUN, and the passes that honour them sit several
    # calls down (`_packed_and_scored` -> `_pack` -> `_choose_encoding`), so they
    # are published here rather than threaded through every signature. Set at
    # pack() entry, read nowhere else.
    _COMPLEMENT_MEMO.clear()
    _OPT.clear()
    _OPT.update(parse_device_options(pins_path))
    _check_option_pins(_OPT, pins, pins_path)
    # Same reason, same lifetime: which part this run targets. `_pin_block` is
    # the only reader (the pin -> block map is package-specific).
    _PART.clear()
    _PART.update(device=device, package=package)
    fanout = _fanout(mod)

    best = [None, None, None]              # (design, macrocell demand, cut set)
    # Why the FIRST failure is worth keeping: a cut set that fails because it
    # leaves a cone unflattenable is ordinary -- the search moves on -- but a
    # netlist that cannot be packed AT ALL fails the same way for every candidate,
    # and the reason is then discarded: a netlist port with no `.pins` row would
    # surface as "no usable macrocell mapping found for this netlist" -- a message
    # about the FABRIC, for a one-line file mismatch. Keep the first reason and
    # hand it back if nothing ever packs.
    first_err = [None]

    def offer(cuts):
        try:
            design, score = _packed_and_scored(mod, nm, drv, pins, pins_path,
                                               fanout, cuts)
        except PackError as e:
            if first_err[0] is None:
                first_err[0] = e
            return None                # this cut set leaves a cone unflattenable
        if best[0] is None or score < best[1]:
            best[0], best[1], best[2] = design, score, frozenset(cuts)
        return score

    if _FORCE_CUTS:
        # Replaces the SEARCH and nothing else: the factoring passes and the
        # withdrawal below run exactly as they would have. That is the point —
        # it lets a cut set be studied apart from whatever pass proposed it.
        if offer(_resolve_cuts(_FORCE_CUTS, nm, drv)) is None:
            raise PackError("ATF_FIT_CUTS: that cut set did not pack: "
                            f"{first_err[0]}") from first_err[0]
    else:
        # Phase 1 — take the shared nets that pay, judged on the finished design.
        # This is the cheap, high-value part of the mapping and it also seeds
        # phase 2.
        seed = frozenset()
        have = offer(seed)
        for net in _shared_nets(mod, nm, drv, fanout):
            score = offer(seed | {net})
            if score is not None and (have is None or score < have):
                seed, have = seed | {net}, score
        # Phase 2 — cone-directed descent from there, over every net in an
        # overflowing cone rather than only the shared ones. Its cost model is
        # cheap enough to search with but does not see the factoring pass, so the
        # best few points it passes through are re-scored for real.
        for cuts, _model in _search_cuts(mod, nm, drv, pins, pins_path, fanout,
                                         seed=seed)[:MAP_RESCORE]:
            offer(cuts)
    # The options ride on the design so the back end can set the config fuses
    # without re-reading the `.pins` (a design built by hand simply has none).
    if best[0] is not None:
        best[0]["options"] = dict(_OPT)
        # After the choice, not inside the scoring loop: the conflict is a
        # property of the RTL, identical for every cut set, so checking it here
        # reports it once and plainly instead of once per candidate wrapped in
        # "every cut set failed".
        _check_clock_polarity(best[0])
    if best[0] is None:
        raise PackError("no usable macrocell mapping found for this netlist "
                        f"-- every cut set failed, the first with: {first_err[0]}"
                        ) from first_err[0]
    if _DUMP_CUTS:
        names = sorted(nm[b] for b in best[2])
        sys.stderr.write("atf-fit: cut set (%d nets): %s\n"
                         % (len(names), ",".join(names)))
    # Hand back any cut that stopped paying — AFTER the choice, never inside the
    # scoring loop above.
    #
    # Scoring cut sets *with* the withdrawal folded in would re-rank them, and
    # pack() would then prefer cut sets it never takes otherwise; keeping the
    # withdrawal after the choice keeps the search as it is. The withdrawal itself
    # is exact (`test_withdraw_cuts.py`). `ATF_FIT_WFC_DUAL=1` enables the
    # dual-column extension.
    if not _NO_WFC:
        _withdraw_free_cuts(best[0])
    return best[0]


# ATF_FIT_NO_WFC=1 keeps every cut the search took, even one that has stopped
# paying for itself (`_withdraw_free_cuts`), so a bisection can turn it off.
# ATF_FIT_WFC_DUAL=1 additionally lets a
# withdrawal publish its cube as a foldback column for complement-face readers.
_NO_WFC = bool(os.environ.get("ATF_FIT_NO_WFC"))
# ATF_FIT_CUTS="net,net,..." forces pack() onto exactly that cut set, skipping
# both search phases; ATF_FIT_DUMP_CUTS=1 prints the chosen set (searched or
# forced) to stderr in the same format, so a run can be replayed from its own log.
# Calibrate before trusting: forcing the set pack() already chooses must
# reproduce a byte-identical .jed, or the injector perturbs something and every
# result taken with it is void.
_FORCE_CUTS = os.environ.get("ATF_FIT_CUTS", "").strip()
_DUMP_CUTS = bool(os.environ.get("ATF_FIT_DUMP_CUTS"))
# ATF_FIT_NO_FX=1 skips algebraic divisor extraction (for bisecting).
_NO_FX = bool(os.environ.get("ATF_FIT_NO_FX"))
# ATF_FIT_NO_FB=1 skips foldback publishing. Without `fx` the packer publishes 14
# instead of 4, and some couple pinned outputs in DIFFERENT blocks into one
# must-share-a-block group, which cannot be placed at all.
_NO_FB = bool(os.environ.get("ATF_FIT_NO_FB"))

# Device options for the CURRENT pack() call, from the `.pins` `set` lines.
# `pack()` fills this at entry; the passes that honour an option read it here.
# Empty means "every option at its default", which is what every caller that
# builds a design dict by hand (the synthetic gates) gets.
_OPT = {}
_PART = {}
# ATF_FIT_NO_COLLAPSE=1 skips `_collapse_nodes` (for bisecting).
_NO_COLLAPSE = bool(os.environ.get("ATF_FIT_NO_COLLAPSE"))

# ATF_FIT_NEST=1 lets the packer publish a foldback whose own cube reads another
# foldback. Correct but ruinous for place-and-route (`tests/sharecnt`: a
# five-minute fit becomes a timeout), so it is off by default.
_NEST = bool(os.environ.get("ATF_FIT_NEST"))
# ATF_FIT_NO_RS=1 skips `_resubstitute`. `ATF_FIT_NO_FX=1` alone does not mean
# "no factoring pass": resubstitution still runs.
_NO_RS = bool(os.environ.get("ATF_FIT_NO_RS"))

# ATF_FIT_SUBSET_FB=1 widens the foldback CANDIDATE set. By default the
# candidates are each OR group's FULL literal set plus its PAIRS, so for a group
# of k literals every intermediate subset (3..k-1) is unreachable — the scorer
# cannot choose what is never generated. A down-counter's borrow chain is
# exactly such intermediates, NESTED PREFIX cubes:
#   !d0&!d1 · !d0&!d1&!d2 · !d0&!d1&!d2&!d3 · !d0&!d1&!d2&!d3&!d4
#
# Small groups get every subset; large ones get pairs plus nested prefixes in
# sorted order, which is the shape a ripple carry/borrow chain factors into
# (bus literals sort into bit order). Strictly a superset of the default
# candidates, so it can only widen the scorer's choice — the cost is pack time.
# ATF_FIT_FB_SPAN=1 lets a foldback candidate be published even when its readers
# sit in DIFFERENT logic blocks — the constructive placer replicates the column
# per block. Requires `ATF_FIT_CONSTRUCTIVE=1` (the z3 model co-locates
# publisher and readers and is UNSAT on a spanning column), and is enforced below
# rather than trusted to the caller.
#
# On `tests/spichip` it helps alone but does NOT COMPOSE with `WFC_DUAL`: with
# both on, the greedy spends its early publishers on the spanning cubes and
# never reaches the packing WFC_DUAL finds, so the result is worse than
# WFC_DUAL alone. Off by default.
_FB_SPAN = (bool(os.environ.get("ATF_FIT_FB_SPAN"))
            and bool(os.environ.get("ATF_FIT_CONSTRUCTIVE")))

# EXPERIMENTAL search knobs, not part of any flow. ATF_FIT_FB_JITTER_TOP is also
# the pool each ATF_FIT_FB_TRIES try picks from.
_FB_SPAN_AFTER = int(os.environ.get("ATF_FIT_FB_SPAN_AFTER", "0"))
_FB_JITTER = os.environ.get("ATF_FIT_FB_JITTER")
_FB_JITTER_TOP = int(os.environ.get("ATF_FIT_FB_JITTER_TOP", "3"))
_FB_RNG = random.Random(int(_FB_JITTER)) if _FB_JITTER is not None else None

# Best of N publisher picks (see `_extract_dual_foldbacks`). Off (1) by default:
# a design that does not ask for it packs with the greedy alone.
_FB_TRIES = int(os.environ.get("ATF_FIT_FB_TRIES", "1"))

_SUBSET_FB = bool(os.environ.get("ATF_FIT_SUBSET_FB"))
_SUBSET_FB_MAX = int(os.environ.get("ATF_FIT_SUBSET_FB_MAX", "6"))


def _packed_and_scored(mod, nm, drv, pins, pins_path, fanout, cuts):
    """Pack with ``cuts`` **and run the factoring pass**, returning
    ``(design, macrocell demand)``.

    Scoring the cut *before* factoring is too myopic: the one cut `tests/spichip`
    most needs — its fan-out-23 shared cube — costs a macrocell up front and only pays
    once the divisor extraction it enables has run. So each candidate is judged on
    the finished design.
    """
    design = _pack(mod, nm, drv, pins, pins_path, fanout, cuts)
    if not _NO_FX:
        _extract_divisors(design)
    if not _NO_RS:
        _resubstitute(design)
    # `set foldback off` in the `.pins` vetoes publishing, exactly as
    # ATF_FIT_NO_FB=1 does — the difference is that the .pins is the project's
    # own statement and the env var is an experiment.
    if not _NO_FB and _OPT.get("foldback", "on") == "on":
        _extract_dual_foldbacks(design)
    return design, _mc_demand(design)


# -- algebraic factoring: double-cube divisor extraction (fx) -----------------
#
# Cutting shared nets out of the cones (above) recovers the sharing `abc` already
# found. What it cannot recover is sharing `abc` never expressed, and after
# flattening that is where the remaining width sits: `tests/spichip`'s down-counter bits
# arrive as 20-26 product terms that are visibly the SAME few sub-functions
# distributed out — `div_strap[0] + div_strap[1]`, `state[0] ⊕ state[1]`,
# `div_cnt == 0`, the rd/wr edge detectors — each multiplying the term count of
# every cone it appears in.
#
# The classic remedy is algebraic: find a *divisor* common to many terms and give
# it a cell of its own. This is `fx`'s double-cube case (Rudell/Brayton). Two
# terms of one cover share a base:
#
#     t1 = b·c1 ,  t2 = b·c2       ==>   b·c1 + b·c2  =  b·(c1 + c2)
#
# so the two-cube divisor `d = c1 + c2` collapses that pair into ONE term
# ``b·d``. Every other pair anywhere in the design with the same `d` collapses
# too, and `d` is computed once on a buried macrocell — the same one-macrocell-
# for-many-terms trade the cut selection makes, but for sharing the netlist never
# contained. The substitution is pure algebra (`d` is read as a literal, in the
# polarity it was published), so it preserves function by construction.
#
# Why this and not foldback: a foldback publishes a single AND cube on a PT1 and
# is read true-only, which narrows a term but cannot merge two (see
# `publish_foldback`). A buried node's sum reaches the UIM, which
# carries both polarities and any number of terms — the mechanism an OR divisor
# needs.


def _cell_specs(design):
    return {**design["outputs"], **design.get("nodes", {})}


def _comb_support(design, sigs):
    """Every signal the combinational cone under ``sigs`` depends on, stopping at
    registers and inputs (which break any loop). Used to keep an extracted node
    from being substituted into a cell it would then depend on."""
    cells = _cell_specs(design)
    seen, todo = set(), list(sigs)
    while todo:
        s = todo.pop()
        if s in seen:
            continue
        seen.add(s)
        spec = cells.get(s)
        if spec is None or spec.get("registered"):
            continue                       # input, or a register's Q: a boundary
        todo.extend(x for term in spec["cover"] for x, _ in term)
    return seen


def _divisor_pairs(cells):
    """``{divisor: [(cell, i, j, base), ...]}`` over every pair of terms in every
    cover. A divisor is the frozenset ``{c1, c2}`` of the two terms' residues once
    their common base is removed; the pair collapses to ``base·divisor``."""
    occ = {}
    for name, spec in cells.items():
        cover = [frozenset(t) for t in spec["cover"]]
        for i in range(len(cover)):
            for j in range(i + 1, len(cover)):
                t1, t2 = cover[i], cover[j]
                base = t1 & t2
                c1, c2 = t1 - base, t2 - base
                if not c1 or not c2:
                    continue               # one term contains the other
                if len(c1) == 1 == len(c2):
                    (s1, p1), (s2, p2) = next(iter(c1)), next(iter(c2))
                    if s1 == s2 and p1 != p2:
                        continue           # c1 + c2 = 1: a merge, not a divisor
                occ.setdefault(frozenset({c1, c2}), []).append((name, i, j, base))
    return occ


_fx_rejects = []


def _apply_divisor(design, node, divisor, places, blocked):
    """Substitute ``node`` (= the OR of ``divisor``'s two cubes) into each pair in
    ``places``, skipping cells in ``blocked``. Returns the number of terms saved."""
    cells = _cell_specs(design)
    by_cell = {}
    for cell, i, j, base in places:
        if cell not in blocked:
            by_cell.setdefault(cell, []).append((i, j, base))
    saved = 0
    for cell, pairs in by_cell.items():
        cover = [frozenset(t) for t in cells[cell]["cover"]]
        used, new = set(), []
        for i, j, base in pairs:
            if i in used or j in used:
                continue                   # a term can only be merged once
            # VERIFY THE IDENTITY BEFORE REWRITING. `base·c1 + base·c2` becomes
            # `base·(c1+c2)` only if these two terms really are the base times the
            # divisor's two cubes. `places` is computed once per round against the
            # covers as they were then; anything that moved since makes the rewrite
            # silently wrong instead of noisy. Skip rather than trust.
            if (i >= len(cover) or j >= len(cover)
                    or not base <= cover[i] or not base <= cover[j]
                    or frozenset({cover[i] - base, cover[j] - base}) != divisor):
                _fx_rejects.append((cell, i, j))
                continue
            used |= {i, j}
            new.append(base | {(node, "P")})
            saved += 1
        if not used:
            continue
        kept = [t for k, t in enumerate(cover) if k not in used]
        out, seen = [], set()
        for term in kept + new:
            if term not in seen:
                seen.add(term)
                out.append(sorted(term))
        cells[cell]["cover"] = out
    return saved


def _substitute_node(cover, name, pos, neg):
    """``cover`` with every ``name`` literal replaced by the node's own cover —
    ``pos`` where it is read true, ``neg`` (its complement) where read complemented.
    A term times a k-term cover becomes k terms; contradictory ones drop out."""
    out, seen = [], set()
    for term in cover:
        tset = frozenset(tuple(x) for x in term)
        sub = pos if (name, "P") in tset else neg if (name, "N") in tset else None
        if sub is None:
            merged = [tset]
        else:
            rest = tset - {(name, "P"), (name, "N")}
            merged = [m for m in (_term_and(rest, cube) for cube in sub)
                      if m is not None]
        for m in merged:
            if m not in seen:
                seen.add(m)
                out.append(sorted(m))
    return out


_collapse_rejects = []


# The sampled equivalence checks (`_inline_is_exact`, `_resub_is_exact`,
# `_ce_is_exact`) evaluate covers BIT-PARALLEL: a signal is one integer whose
# bit i is its value in sample i, so a cover is evaluated for every sample at
# once: the same samples and the same answer as a one-sample-at-a-time loop, at a
# fraction of the time.
_SAMPLE_COLUMNS = {}


def _sample_columns(seed, nsigs, samples):
    """``(full, cols)``: bit i of ``cols[k]`` is bit k of the i-th sample, the
    samples being every input when ``2**nsigs <= samples``, else ``samples``
    draws from ``random.Random(seed)``. Each check re-seeds on every call, so
    this depends on the signal COUNT only and is cached -- a pure function of
    its key, so the cache cannot make one fit depend on another."""
    key = (seed, nsigs, samples)
    got = _SAMPLE_COLUMNS.get(key)
    if got is None:
        total = 1 << nsigs
        if total <= samples:
            picks = range(total)
        else:
            rng = random.Random(seed)
            picks = [rng.randrange(total) for _ in range(samples)]
        cols = [0] * nsigs
        for i, bits in enumerate(picks):
            k = 0
            while bits:
                if bits & 1:
                    cols[k] |= 1 << i
                bits >>= 1
                k += 1
        got = _SAMPLE_COLUMNS[key] = ((1 << len(picks)) - 1, cols)
    return got


def _eval_columns(cover, val, full):
    """`_eval_cover` for every sample at once (``val``: signal -> column)."""
    tot = 0
    for term in cover:
        v = full
        for sig, pol in term:
            m = val.get(sig, 0)
            v &= (full ^ m) if pol == "N" else m
        tot |= v
    return tot


def _inline_is_exact(old, new, name, pos, samples=512):
    """Does replacing ``name`` by its cover leave the reader's function alone?

    `_substitute_node` and `_complement` are individually exact
    (property-tested). Rather than trust the orchestration, CHECK the result:
    sample the shared support and compare the rewritten cover against the
    original evaluated with the node in place. A mismatch means skip this inline,
    not ship a wrong design. This checks one inline; it cannot see a fault
    elsewhere in the factoring passes (`test_pack_equiv` covers the whole
    design).
    """
    sigs = sorted({s for t in list(old) + list(new) + list(pos) for s, _ in t}
                  - {name})
    if not sigs:
        return True
    full, cols = _sample_columns(0xC0FFEE, len(sigs), samples)
    val = dict(zip(sigs, cols))
    want = _eval_columns(old, {**val, name: _eval_columns(pos, val, full)}, full)
    return _eval_columns(new, val, full) == want


def _collapse_nodes(design):
    """Inline a node into its readers wherever doing so is free, to a fixpoint.

    This is the *packing* half of the front end. `abc` hands us a multi-level
    network whose nodes are already macrocell-shaped (each a sum of a handful of
    product terms) — `tests/spichip` arrives as 136 of them and not one is wider than
    seven terms. There are only 64 macrocells, so nodes must be merged; but a
    merge is only free while the reader's own sum still holds the result. Inlining
    node `n` into a reader costs `|n|-1` extra terms per occurrence and gives back
    a whole macrocell, so it is taken exactly when the macrocell count strictly
    drops. Whatever cannot be merged for free stays a macrocell of its own — which
    is what a buried node is for.

    A node read *complemented* is inlined through its complement cover
    (:func:`_complement`), not refused: `abc` expresses ORs as inverted ANDs, so
    refusing complemented reads would pin most of the network in place.
    """
    freed = 0
    while True:
        cells = _cell_specs(design)
        for name, spec in list(design.get("nodes", {}).items()):
            if spec.get("registered") or spec.get("toggle"):
                continue                   # a register's Q is read, not inlined
            readers, npos, nneg = [], 0, 0
            for rname, rspec in cells.items():
                if rname == name:
                    continue
                up = un = 0
                for term in rspec["cover"]:
                    tset = {tuple(x) for x in term}
                    up += (name, "P") in tset
                    un += (name, "N") in tset
                if up or un:
                    readers.append((rname, rspec, up, un))
                npos, nneg = npos + up, nneg + un
            if not readers:
                continue
            # A node's VALUE is its cover only when `invert` is clear; an
            # inverted cell publishes NOT(cover). Inlining the raw cover for an
            # `invert=True` node substitutes the exact complement of the node's
            # value -- silently, since the cover alone looks well-formed. That is
            # how `div_cnt[0]` came to be stuck at 0: `$w$or$85$y` is
            # `state[0] & state[1]` with `invert=True` (an OR stored as an
            # inverted AND, which is how `abc` writes ORs), so inlining it raw
            # put the UNREACHABLE `state[0] & state[1]` where its always-true
            # complement belonged, and every term guarded by it died.
            raw = [frozenset(tuple(x) for x in t) for t in spec["cover"]]
            try:
                if spec.get("invert"):
                    pos = _complement(raw)     # value = NOT(cover)
                    neg = raw if nneg else []
                else:
                    pos = raw
                    neg = _complement(raw) if nneg else []
            except PackError:
                continue                   # complement too wide to inline through
            if not pos or any(not c for c in pos):
                continue                   # constant value: leave it alone
            if nneg and (not neg or any(not c for c in neg)):
                continue                   # constant complement: leave it alone
            # Exact cost: one macrocell back, minus whatever cascade the readers
            # grow by. Break-even is not enough — only take a strict saving.
            delta = -1
            for _r, s, up, un in readers:
                n0 = len(s["cover"])
                n1 = n0 + up * (len(pos) - 1) + un * (len(neg) - 1)
                delta += _expanders(n1, _own_terms(s)) - _expanders(n0, _own_terms(s))
            if delta >= 0:
                continue
            rewritten = []
            for _rname, rspec, _up, _un in readers:
                nc = _substitute_node(rspec["cover"], name, pos, neg)
                if not _inline_is_exact(rspec["cover"], nc, name, pos):
                    rewritten = None
                    break
                rewritten.append((rspec, nc))
            if rewritten is None:
                _collapse_rejects.append(name)
                continue                   # this inline would change the logic
            for rspec, nc in rewritten:
                rspec["cover"] = nc
            del design["nodes"][name]
            freed += 1
            break
        else:
            return freed


def _extract_divisors(design, max_nodes=64):
    """Extract double-cube divisors into buried combinational nodes, greedily and
    to a fixpoint, keeping the cheapest design seen.

    Each round takes the divisor that collapses the most term pairs, publishes it
    as a node, and substitutes it everywhere it fits. One node costs a macrocell
    and pays for itself once it merges enough terms to drop a cascade expander, so
    the run is scored by :func:`_mc_demand` and rewound to its best point — a
    divisor that only broke even leaves nothing behind.
    """
    import copy

    best, best_demand = copy.deepcopy(design), _mc_demand(design)
    taken = 0
    while taken < max_nodes:
        occ = _divisor_pairs(_cell_specs(design))
        candidates = sorted(((len(p), sorted(_cube_key(c) for c in d), d, p)
                             for d, p in occ.items() if len(p) > 1),
                            key=lambda x: (-x[0], x[1]))
        if not candidates:
            break
        _n, _key, divisor, places = candidates[0]
        node = f"fx${taken}"
        # A cell may not read a node that (transitively, through combinational
        # logic only) depends on that same cell — that would be a real loop.
        support = _comb_support(design, {s for cube in divisor for s, _ in cube})
        blocked = {c for c in support if not (_cell_specs(design).get(c) or {}).get("registered")}
        # `_apply_divisor` REWRITES covers to reference `node` before we know
        # whether the divisor is worth keeping. Bailing out without undoing them
        # would leave covers referencing a signal that does not exist, which
        # evaluates as 0 and silently changes the logic. Snapshot first and roll
        # back on the bail.
        undo = copy.deepcopy({"outputs": design["outputs"],
                              "nodes": design.get("nodes", {})})
        saved = _apply_divisor(design, node, divisor, places, blocked)
        if saved < 2:
            design["outputs"], design["nodes"] = undo["outputs"], undo["nodes"]
            break                          # nothing left worth a macrocell
        design.setdefault("nodes", {})[node] = {
            "cover": [sorted(cube) for cube in divisor],
            "invert": False, "toggle": False, "registered": None}
        taken += 1
        if not _NO_COLLAPSE:
            _collapse_nodes(design)   # fold chained factors back together
        demand = _mc_demand(design)
        if demand < best_demand:
            best, best_demand = copy.deepcopy(design), demand
    design["outputs"], design["nodes"] = best["outputs"], best["nodes"]
    return best_demand


def _drop_unread_cuts(design, cut_names):
    """Delete cut nodes nothing reads — a cut whose every reader chose the inlined
    form is not logic, just a wasted macrocell. Runs after ``_collect_nodes``, so
    buried registers (collected last) count as readers too."""
    cut_names = set(cut_names) & set(design["nodes"])
    while True:
        read = set()
        for name, spec in list(design["outputs"].items()) + list(design["nodes"].items()):
            if name in cut_names and name not in read:
                pass                       # its own literals count only if it is kept
            for term in spec["cover"]:
                read.update(s for s, _ in term)
            read.update(s for s, _ in spec.get("oe") or [])
        dead = {n for n in cut_names if n not in read}
        # A cut read only by another dead cut is dead too, so iterate.
        if not dead:
            return
        for n in dead:
            del design["nodes"][n]
        cut_names -= dead


def _pack(mod, nm, drv, pins, pins_path, fanout, cuts):
    """One packing pass with ``cuts`` (a set of nets) materialized as buried
    combinational nodes instead of being inlined into their readers."""
    design = {"inputs": {}, "outputs": {}}
    aset_nodes = {}          # async-set registers split off pinned outputs (buried)
    oe_goe_nodes = {}        # cells computing an enable too wide for PT5 (buried)
    # Pass 1: the port nets are the flattener's boundary — it must stop there and
    # emit the port's name, never inline through it. Cut nets join them: each
    # becomes a macrocell of its own, read back through its feedback.
    ports = set()
    for pn, p in mod["ports"].items():
        ports.update(b for b in p["bits"] if isinstance(b, int))
    flat = _Flattener(nm, drv, ports | set(cuts))
    # Two flattenings, offered to every cell: one that reads the cut nodes back as
    # single literals, one that inlines them as before. Publishing a shared node
    # does not oblige a cone to read it, and a cone that CONTAINS the cut (a
    # counter bit whose own Q hides inside the shared cube) needs the inlined form
    # to re-encode itself. `_choose_encoding` takes whichever is narrower.
    flats = (flat, _Flattener(nm, drv, ports)) if cuts else (flat,)
    cut_nodes = {}
    for net in sorted(cuts):
        name = nm[net]
        cover, invert = _best_polarity(flat, net, f"node {name}")
        cut_nodes[name] = {"cover": cover, "invert": invert, "toggle": False,
                           "registered": None}

    # TWO PORTS CAN LAND ON ONE NET -- see `_shared_net_owners`.
    net_owner = _shared_net_owners(mod)

    def _port_sig(pn, i, width):
        return pn if width == 1 else f"{pn}[{i}]"

    for pn, p in mod["ports"].items():
        width = len(p["bits"])
        for i, bit in enumerate(p["bits"]):
            # A constant-tied port has no net and so no name in `nm`; its
            # identity is the port itself.
            sig = nm[bit] if isinstance(bit, int) else _port_sig(pn, i, width)
            row = _pins_row(pins, pn, i, width, pins_path)
            if p["direction"] == "input":
                # clk/clr are global-network inputs, not array (UIM) sources.
                if row["role"] in ("clk", "clr"):
                    continue
                design["inputs"][sig] = {"pin": row["pin"]}
            elif p["direction"] in ("output", "inout"):
                # An inout is a tri-state output whose pad is also read back into
                # the array by other logic (resolved through the feedback
                # machinery — no special macrocell config). It is driven via a
                # $_TBUF_, so _cover_for returns its data cone + OE just like a
                # tri-state `out`.
                if p["direction"] == "inout" and row["role"] != "io":
                    raise PackError(f"inout {sig} must have role 'io' in {pins_path}")
                if not isinstance(bit, int):
                    design["outputs"][_port_sig(pn, i, width)] = _const_output(
                        bit, pn, i, width, p["direction"], row, pins_path)
                    continue
                owner = net_owner.get(bit)
                if owner is not None:
                    # Shared net: key by PORT name so both pins survive.
                    sig = _port_sig(pn, i, width)
                    if owner != (pn, i):
                        ow, oi = owner
                        owner_sig = _port_sig(ow, oi, len(mod["ports"][ow]["bits"]))
                        design["outputs"][sig] = {
                            "pin": row["pin"], "cover": [[(owner_sig, "P")]],
                            "invert": False, "toggle": False, "registered": None,
                            "oe": None, "attrs": row.get("attrs", [])}
                        continue
                data_net, oe, oe_cone, clock_net, reset_net, set_net, dff = \
                    _output_cone(mod, bit, nm, drv, fanout)
                if oe_cone is not None:
                    # Too wide for PT5 -> a macrocell computes it and a global
                    # net carries it (`goe.py`). One node per distinct enable
                    # NET, so a bus sharing an enable shares the cell and the
                    # net: `oe_goe` names the signal, the solver picks which of
                    # the six nets and checks a source exists.
                    oe_goe = _oe_goe_node(oe_cone, oe_goe_nodes, flats, nm, drv)
                else:
                    oe_goe = None
                if isinstance(data_net, str):
                    # A tri-state pad whose data is a constant: `en ? 1'bz : 1'b0`
                    # is an open-drain pad. The data is an empty cover, inverted
                    # for 1, as for a constant output; the enable is the pad's
                    # output enable, as for any tri-state pad.
                    if data_net not in ("0", "1"):
                        raise PackError(
                            f"{p['direction']} {sig}: its tri-state data is the "
                            f"constant {data_net!r}, which is not 0 or 1.")
                    design["outputs"][sig] = {
                        "pin": row["pin"], "cover": [],
                        "invert": data_net == "1", "toggle": False,
                        "registered": None, "oe": oe, "oe_goe": oe_goe,
                        "attrs": row.get("attrs", [])}
                    continue
                registered = _registered_spec(
                    clock_net, reset_net, nm, drv, pins, f"output {sig}",
                    set_net=set_net,
                    posedge=_DFF_FLAVOURS[dff["type"]][2] if dff else True,
                    latch=_is_latch(dff))
                if registered and registered.get("async_set") and oe is not None:
                    # A TRI-STATE async-set output is the one real PT5 conflict:
                    # the enable is a product term and so is the set, and there is
                    # only one PT5. Split it — the register becomes a buried node
                    # and this pin a pass-through that reads it back, so the pad
                    # macrocell's PT5 is free for the enable.
                    #
                    # An always-driven async-set output is NOT a conflict.
                    # `oe_mux=VCC_pt5` is one encoding with
                    # two readings, disambiguated by `pt5_func`: PT5 when
                    # `pt5_func=oe`, and plain VCC when `pt5_func=as`. So a
                    # macrocell can hold the register, async-set it from PT5, and
                    # still drive its pad with a permanently-enabled output
                    # (`pt5_func=as`, `pt5_mux=as_oe`, `oe_mux=VCC_pt5`,
                    # `o_mux=sync`) -- and publish a foldback on PT1 at the same
                    # time.
                    node = f"{sig}$areg"
                    cover, invert, toggle = _choose_encoding(
                        flats, data_net, dff, nm, drv, registered, f"buried {node}")
                    aset_nodes[node] = {"cover": cover, "invert": invert,
                                        "toggle": toggle, "registered": registered}
                    design["outputs"][sig] = {
                        "pin": row["pin"], "cover": [[(node, "P")]], "invert": False,
                        "toggle": False, "registered": None, "oe": oe,
                        "oe_goe": oe_goe, "attrs": row.get("attrs", [])}
                    continue
                # A registered output may be a counter/toggle bit (`D = Q ⊕ E`),
                # realized as an XOR self-toggle when that saves product terms;
                # otherwise the internal combinational tree `abc` built is inlined
                # into the single sum-of-products a macrocell realizes (cascade
                # covers it beyond five terms).
                cover, invert, toggle = _choose_encoding(
                    flats, data_net, dff, nm, drv, registered, f"output {sig}")
                design["outputs"][sig] = {"pin": row["pin"], "cover": cover,
                                          "invert": invert, "toggle": toggle,
                                          "registered": registered, "oe": oe,
                                          "oe_goe": oe_goe,
                                          "attrs": row.get("attrs", [])}

    design["nodes"] = _collect_nodes(mod, nm, drv, design, pins, flats,
                                     seed={**aset_nodes, **cut_nodes, **oe_goe_nodes})
    _drop_unread_cuts(design, cut_nodes)
    # Move register enables onto PT4. After node collection, because
    # "is this enable literal still a routable signal?" is only answerable once
    # the cut set is fixed; before the input registration below, so an enable
    # literal that is a package pin gets its UIM column like any other.
    # `ATF_FIT_NO_CE=1` turns it off.
    if os.environ.get("ATF_FIT_NO_CE") != "1":
        _apply_clock_enables(design, nm, drv, pins)
    # An async-set signal (a $_DFF_PP1_ set) feeds a PT5 product term, so unlike a
    # plain global clear it must be an ARRAY input. It is typically the same pin
    # used for GCLR (a clr pin, otherwise skipped as an array source at line ~798)
    # — add it here so the router gives it a UIM column; its GCLR use by other
    # registers is an independent global net and coexists.
    # A product-term clock (PT4) likewise reads its clock signal as an array input;
    # for the common case (`tests/spichip`'s strap latches) that signal is the clr pin, so
    # it too must be added here rather than left skipped as a global-only pin.
    for spec in list(design["outputs"].values()) + list(design["nodes"].values()):
        reg = spec.get("registered") or {}
        for extra in (reg.get("async_set"), reg.get("ptclk")):
            if extra and extra["sig"] not in design["inputs"]:
                design["inputs"][extra["sig"]] = {"pin": pins[extra["sig"]]["pin"]}
        # A clock-enable term (PT4) is read from the array like any other product
        # term, so a pin appearing in it needs its UIM column too.
        for sig, _pol in (reg.get("ce") or {}).get("term", []):
            if sig in pins and sig not in design["inputs"] \
                    and sig not in design["outputs"]:
                design["inputs"][sig] = {"pin": pins[sig]["pin"]}
        # …and the same for a clk/clr pin read as plain data by some cover.
        for sig in {s for term in spec["cover"] for s, _ in term}:
            if sig in pins and sig not in design["inputs"] and sig not in design["outputs"]:
                design["inputs"][sig] = {"pin": pins[sig]["pin"]}

    # A DECLARED OUTPUT PIN THAT NOTHING DRIVES IS A BUG, NOT A FIT. The pinout
    # is the one thing `.pins` is the authority on, and quietly emitting a
    # bitstream that leaves a declared pin dead is the worst failure a fitter
    # can produce: it verifies, it prints no warning, and the bench looks like a
    # broken board. Checked by PIN NUMBER, not by name,
    # so it holds however signals are renamed on the way through.
    placed = {sp["pin"] for sp in design["outputs"].values() if sp["pin"] is not None}
    for psig, prow in pins.items():
        if prow["role"] in ("out", "io") and prow["pin"] is not None \
                and prow["pin"] not in placed:
            raise PackError(
                f"{psig} is declared on pin {prow['pin']} ({prow['role']}) in "
                f"{pins_path}, but nothing in the fit drives that pin -- refusing "
                f"to emit a bitstream with a pinout the .pins does not describe")
    return design
