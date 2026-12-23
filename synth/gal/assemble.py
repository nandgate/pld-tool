#!/usr/bin/env python3
"""GAL assembler: an SOP netlist and a pin map -> a JEDEC fuse map.

Consumes the SOP netlist (`<top>.json` from front.py) plus a pin map
(`<top>.pins`), and emits a JEDEC fuse map (`<top>.jed`) for the device
`--device` names. With --diff <ref.jed> it instead reports fuse differences
against a reference `.jed`, such as GALasm's.

Pure Python, platform-neutral.

Pin map format (`<top>.pins`), one signal per line:

    <signal>  <pin>  in|out|io|clk      # '#' comments allowed
"""

import argparse
import json
import re
import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devices
import fitreport

# One resolved output. terms = SOP (list of [(pin, negated), ...]); for a
# registered output the terms are its D (next-state) function. oe_term = the
# single tri-state OE product term, or None (always driven / no per-mc OE).
# registered = driven by a D-flip-flop. clock_pin = the flop's clock pin (or None).
# async_reset = the single active-high AR product term for a flop with an async
# reset-to-0 ($_DFF_PP0_, $_DFF_PN0_) or set-to-1 ($_DFF_PP1_, $_DFF_PN1_), or
# None; an active-low control's term is its complement. The GAL22V10
# folds it onto the global AR row. AR always clears the FLOP to 0 -- see async_set
# for how that becomes a 1 at the pad.
# async_set = this output is an async SET-to-1 ($_DFF_P?1_): the flop stores the
# COMPLEMENT of the logical output, so AR clearing it presents 1 at the pin. Its
# `terms` are therefore a cover of !D and `inverted` is forced True.
# sync_preset = the single active-high SP product term for a flop with a sync
# preset-to-1 ($_SDFF_PP1_), or None; folds onto the GAL22V10 global SP row.
Out = namedtuple("Out", "terms inverted oe_term registered clock_pin "
                        "async_reset sync_preset async_set")


# ---- inputs -----------------------------------------------------------------

def parse_pins(path):
    pinmap = {}      # signal -> (pin, role)
    for lineno, raw in enumerate(open(path), 1):
        line = raw.split("#", 1)[0].split()
        if not line:
            continue
        if len(line) != 3 or line[2] not in ("in", "out", "io", "clk"):
            sys.exit(f"{path}:{lineno}: expected '<signal> <pin> in|out|io|clk'")
        sig, pin, role = line[0], int(line[1]), line[2]
        pinmap[sig] = (pin, role)
    return pinmap


def bind_pins(pinmap, mod):
    """The pin map with each one-bit port's row named as the netlist names it.

    A one-bit port (a scalar, or a `[0:0]` vector) is `pn` in the netlist; its
    row may say `pn` or `pn[0]`. Row order is kept: it is the trace's column
    order."""
    one_bit = {pn for pn, p in mod["ports"].items() if len(p["bits"]) == 1}
    return {(s[:-3] if s.endswith("[0]") and s[:-3] in one_bit
             and s[:-3] not in pinmap else s): v for s, v in pinmap.items()}


def load_module(json_path, top):
    data = json.loads(Path(json_path).read_text())
    if top not in data.get("modules", {}):
        sys.exit(f"assemble: module {top!r} not in {json_path}")
    return data["modules"][top]


def net_names(mod):
    name = {}

    def add(pn, bits, overwrite):
        for i, b in enumerate(bits):
            label = f"{pn}[{i}]" if len(bits) > 1 else pn
            if overwrite or b not in name:
                name[b] = label

    # Input ports are authoritative: a net driven by an input pad must keep the
    # input's name. Otherwise a pass-through output (`assign y = a;`, which aliases
    # y's port bit onto a's net) would clobber the name to "y", and the literal
    # would resolve to y's own pin -- emitting y = y (a self-feedback loop) or
    # binding other outputs' literals to the wrong pin. verify.py can't catch this
    # (it shares this resolution), so input-name priority is the fix.
    for pn, p in mod["ports"].items():
        if p["direction"] == "input":
            add(pn, p["bits"], overwrite=True)
    for pn, p in mod["ports"].items():
        if p["direction"] != "input":
            add(pn, p["bits"], overwrite=False)
    for nn, net in mod["netnames"].items():
        if nn.startswith("$"):
            continue
        add(nn, net["bits"], overwrite=False)
    return name


def output_drivers(mod):
    drv = {}
    for c in mod["cells"].values():
        for port, d in c.get("port_directions", {}).items():
            if d == "output":
                for b in c["connections"][port]:
                    drv[b] = c
    return drv


def sop_terms(cell):
    """$sop cell -> list of product terms; each term = list of (input_net, negated)."""
    A = cell["connections"]["A"]
    W = int(cell["parameters"]["WIDTH"], 2)
    D = int(cell["parameters"]["DEPTH"], 2)
    T = cell["parameters"]["TABLE"][::-1]
    terms = []
    for d in range(D):
        row = T[d * 2 * W:(d + 1) * 2 * W]
        lits = []
        for i in range(W):
            neg, pos = row[2 * i], row[2 * i + 1]   # Yosys pair order: (complement, true)
            if pos == "1":
                lits.append((A[i], False))
            elif neg == "1":
                lits.append((A[i], True))
        terms.append(lits)
    return terms


def _resolve_logic(label, net, nm, drv, pinmap):
    """A net -> (terms, inverted), terms as lists of (pin, negated). Follows one
    output inverter; handles constants and direct primary-input pass-through."""
    if isinstance(net, str):                     # tied to a constant ('0'/'1')
        return ([[]] if net == "1" else []), False     # const-1 = one empty term; const-0 = no terms
    cell = drv.get(net)
    inverted = False
    if cell and cell["type"] in ("$_NOT_", "$not"):
        inverted = True
        net = cell["connections"]["A"][0]
        cell = drv.get(net)
    if cell is None:                             # direct wire from a primary input
        signame = nm.get(net)
        if signame in pinmap:
            return [[(pinmap[signame][0], False)]], inverted
        sys.exit(f"assemble: {label!r} drives net {net} ({signame}) with "
                 f"no pin assignment")
    if cell["type"] != "$sop":
        # A net driven by another output's flop/buffer ($_DFF_P_ / $_TBUF_) that
        # names a pin is a direct feedback pass-through (e.g. `q1 <= q0`): resolve
        # it to a single literal on that pin, same as reading it inside an SOP.
        signame = nm.get(net)
        if signame in pinmap:
            return [[(pinmap[signame][0], False)]], inverted
        sys.exit(f"assemble: {label!r} is not driven by a 2-level SOP "
                 f"(got {cell['type']}); re-run front.py")
    terms = []
    for term in sop_terms(cell):
        lits = []
        for lit_net, neg in term:
            signame = nm.get(lit_net)
            if signame not in pinmap:
                sys.exit(f"assemble: literal net {lit_net} ({signame}) in "
                         f"{label!r} has no pin assignment")
            lits.append((pinmap[signame][0], neg))
        terms.append(lits)
    return terms, inverted


# Cap on the raw product count while multiplying out a complement. The expansion
# picks one literal per term, so it is bounded by the product of the term widths;
# real GAL cones are far below this, and a design that blows it would overrun the
# 16-PT macrocell budget anyway.
MAX_COMPLEMENT_PRODUCTS = 20000


def _absorb(products):
    """Drop any product that CONTAINS another (a + a*b = a), incl. duplicates."""
    keep = []
    for p in sorted(products, key=len):
        if not any(q <= p for q in keep):
            keep.append(p)
    return keep


def _sop_eval(terms, assign):
    """Evaluate an SOP under {pin: bool}. [] = const 0; [[]] = const 1."""
    return any(all(assign[pin] != neg for pin, neg in t) for t in terms)


def _complement_terms(label, terms):
    """SOP -> an SOP of its complement, exactly, by De Morgan:
    !(t1 + t2 + ...) = !t1 * !t2 * ..., where each !ti is the sum of that term's
    negated literals. Multiplying out therefore picks one negated literal per
    term; products carrying both polarities of a pin are 0 and drop out, and
    products containing another product are absorbed. Used for an async SET
    output, whose flop must store !D (see Out.async_set)."""
    if not terms:
        return [[]]                                  # !0 = 1
    if any(not t for t in terms):
        return []                                    # a const-1 term => sum is 1; !1 = 0
    products = [frozenset()]
    for term in terms:
        grown = {}
        for prod in products:
            for pin, neg in term:
                if (pin, neg) in prod:               # would contradict its own complement
                    continue
                grown[prod | {(pin, not neg)}] = None
        if len(grown) > MAX_COMPLEMENT_PRODUCTS:
            sys.exit(f"assemble: {label!r} is an async-set output whose !D "
                     f"expansion exceeds {MAX_COMPLEMENT_PRODUCTS} products. "
                     f"Simplify the next-state logic, or use a synchronous set "
                     f"(it folds into the D product terms).")
        products = _absorb(list(grown))
    out = [sorted(p) for p in products]

    # Self-check: the complement is pure Boolean algebra, but this file has twice
    # shipped a gate that shared a model with the thing it was checking, so prove
    # it against the ORIGINAL cover rather than trusting the derivation.
    pins = sorted({p for t in terms for p, _ in t})
    if len(pins) <= 16:
        for bits in range(1 << len(pins)):
            assign = {p: bool(bits >> k & 1) for k, p in enumerate(pins)}
            if _sop_eval(out, assign) == _sop_eval(terms, assign):
                sys.exit(f"assemble: internal error complementing {label!r} "
                         f"(mismatch at {assign})")
    return out


def _resolve_oe(label, net, nm, drv, pinmap):
    """A tri-state enable net -> a SINGLE OE product term [(pin, neg), ...].
    The GAL output-enable is one active-high product term, so an OR (multi-term)
    enable is rejected -- restructure it or move the design to a CPLD."""
    if isinstance(net, str):                     # constant enable
        if net == "1":
            return None                          # always enabled
        sys.exit(f"assemble: {label!r} is permanently tri-stated (enable = 0); "
                 f"remove the output or drive it")
    terms, inverted = _resolve_logic(label, net, nm, drv, pinmap)
    if inverted:
        # !(t1|t2|...) collapses to one product term only when there is a single
        # single-literal term (=> one negated literal); anything else is not 1 PT.
        if len(terms) == 1 and len(terms[0]) == 1:
            pin, neg = terms[0][0]
            return [(pin, not neg)]
        sys.exit(f"assemble: {label!r} tri-state enable is a negated multi-literal "
                 f"expression; the GAL OE must be a single product term")
    if not terms:                                # const-0 (never enabled)
        sys.exit(f"assemble: {label!r} is permanently tri-stated (enable = 0)")
    if len(terms) != 1:
        sys.exit(f"assemble: {label!r} tri-state enable needs {len(terms)} product "
                 f"terms (an OR); the GAL OE is a SINGLE product term. Restructure "
                 f"the enable or move the design to a CPLD.")
    return terms[0]


def _resolve_control(label, net, nm, drv, pinmap, what, term_name, active_low=False):
    """A global control net (async reset -> AR, or sync preset -> SP) -> a SINGLE
    active-high product term [(pin, neg), ...]. Like the tri-state OE, the term is
    one product term, so an OR (multi-term) control is rejected. A control that is
    never active resolves to None. `active_low`: the control acts while the net is
    0, so the term is the net's complement. `what`/`term_name` shape the errors."""
    if isinstance(net, str):                     # constant control
        if net == ("1" if active_low else "0"):
            return None                          # never active
        sys.exit(f"assemble: {label!r} {what} is tied "
                 f"{'low' if active_low else 'high'} (always active)")
    terms, inverted = _resolve_logic(label, net, nm, drv, pinmap)
    inverted ^= active_low
    if inverted:
        if len(terms) == 1 and len(terms[0]) == 1:
            pin, neg = terms[0][0]
            return [(pin, not neg)]
        sys.exit(f"assemble: {label!r} {what} is a negated multi-literal "
                 f"expression; the global {term_name} must be a single product term")
    if not terms:                                # const-0 (never)
        return None
    if len(terms) != 1:
        sys.exit(f"assemble: {label!r} {what} needs {len(terms)} product terms "
                 f"(an OR); the global {term_name} is a SINGLE product term. "
                 f"Restructure it or move the design to a CPLD.")
    return terms[0]


def _tbuf_data_enable(cell, ynet):
    """($_TBUF_ / $tribuf) output bit `ynet` -> (data_net, enable_net)."""
    conns = cell["connections"]
    j = conns["Y"].index(ynet)
    return conns["A"][j], conns["E"][0]


def _resolve_output_bit(label, net, nm, drv, pinmap, pad_read=False):
    """One output bit -> an Out. Peels, from the pad inward, an optional tri-state
    buffer ($_TBUF_, the per-pin output-enable) and then an optional register
    (LEGACY_DFFS: plain, async reset or set of either polarity, sync preset).
    The two compose: a
    registered output can drive the pad through its own OE term (the GAL22V10 keeps
    an OE row even for a flop). Whatever remains -- the register's D or the buffer's
    data cone -- is resolved as an ordinary SOP.

    `pad_read`: the design also reads this pin. A registered cell feeds back its
    flip-flop, not its pin, so a register behind the buffer cannot live in this
    cell: the pin becomes a combinational copy of the flip-flop's own pin, or,
    with no such pin, it is refused."""
    oe_term = None
    registered = False
    clock_pin = None
    async_reset = None
    sync_preset = None
    async_set = False
    if not isinstance(net, str):
        cell = drv.get(net)
        ctype = cell["type"] if cell else None
        buffered = ctype in ("$_TBUF_", "$tribuf")
        if buffered:                             # tri-state buffer (outermost)
            net, en_net = _tbuf_data_enable(cell, net)
            oe_term = _resolve_oe(label, en_net, nm, drv, pinmap)
            cell = drv.get(net)                  # ...may sit in front of a register
            ctype = cell["type"] if cell else None
        if buffered and pad_read and ctype in LEGACY_DFFS:
            own = nm.get(net)
            if own in pinmap and own != label:
                return Out([[(pinmap[own][0], False)]], False, oe_term, False,
                           None, None, None, False)
            sys.exit(f"assemble: {label!r} is read back from its pin, but the "
                     f"flip-flop behind its tri-state has no pin of its own. A "
                     f"registered cell feeds back its flip-flop, not its pin: give "
                     f"the flip-flop an output pin, and {label} becomes a "
                     f"tri-state copy of it.")
        if ctype in LEGACY_DFFS:
            registered = True                    # C=clock, D=data, R=reset/set/preset
            clk_net = cell["connections"]["C"][0]
            signame = nm.get(clk_net)
            if signame not in pinmap:
                sys.exit(f"assemble: {label!r} register clock net {clk_net} "
                         f"({signame}) has no pin assignment (declare it 'clk')")
            clock_pin = pinmap[signame][0]
            if ctype in ASYNC_DFFS:              # async reset/set -> AR
                async_set = ctype.endswith("1_")
                async_reset = _resolve_control(
                    label, cell["connections"]["R"][0], nm, drv, pinmap,
                    "async set" if async_set else "async reset", "AR",
                    active_low=ctype.startswith("$_DFF_PN"))
            elif ctype == "$_SDFF_PP1_":         # sync preset-to-1 -> SP
                sync_preset = _resolve_control(label, cell["connections"]["R"][0],
                                               nm, drv, pinmap, "sync preset", "SP")
            net = cell["connections"]["D"][0]
    terms, inverted = _resolve_logic(label, net, nm, drv, pinmap)
    if async_set:
        # There is no async PRESET on a GAL: AR only ever clears the flop to 0. But
        # the OLMC's S0 (XOR) fuse sits DOWNSTREAM of the register, so a flop
        # holding !Q behind an active-low output reads 1 at the pin when AR fires.
        # That is the async set, on one macrocell. Cover !D and force the output active-low; `inverted` already
        # means "the array plane holds the complement of the pad", which for a
        # registered output is exactly what the flop stores.
        if not inverted:
            terms = _complement_terms(label, terms)
        inverted = True
    return Out(terms, inverted, oe_term, registered, clock_pin, async_reset,
               sync_preset, async_set)


# The register shapes a GAL takes. An async reset or set, either polarity, is the
# 22V10's one AR product term; an active-low control is its complement.
ASYNC_DFFS = ("$_DFF_PP0_", "$_DFF_PP1_", "$_DFF_PN0_", "$_DFF_PN1_")
LEGACY_DFFS = ("$_DFF_P_",) + ASYNC_DFFS + ("$_SDFF_PP1_",)


def refuse_cpld_registers(mod, pinmap, dev):
    """A GAL/22V10 register is rising-edge and drives a pin. Refuse anything else
    by name here -- an unpeeled flip-flop would otherwise be read as a wire."""
    nm = net_names(mod)
    port_nets = {b for p in mod["ports"].values() for b in p["bits"]}
    for c in mod["cells"].values():               # a register behind a tri-state
        if c["type"] in ("$_TBUF_", "$tribuf"):   # buffer still drives its pin
            for a, y in zip(c["connections"]["A"], c["connections"]["Y"]):
                if y in port_nets:
                    port_nets.add(a)
    for c in mod["cells"].values():
        t = c["type"]
        if not t.startswith(("$_DFF", "$_SDFF")):
            continue
        q = c["connections"]["Q"][0]
        name = nm.get(q, q)
        if t not in LEGACY_DFFS:
            sys.exit(f"assemble: {name!r} is a {t} (falling-edge clock); the "
                     f"{dev.NAME} register is clocked on the rising edge.")
        if q not in port_nets and name not in pinmap:
            sys.exit(f"assemble: register {name!r} has no pin; the {dev.NAME} has no "
                     f"buried flip-flops.")


def extract_outputs(mod, pinmap):
    """{output_signal: Out}. Scalar and bus outputs (one entry per bus bit, keyed
    `name[k]`). `inout` ports are treated as outputs too (driven via a tri-state
    $_TBUF_ and fed back into the array). A registered output is driven by a
    D-flip-flop; its Q feeds back like any I/O pin."""
    nm = net_names(mod)
    drv = output_drivers(mod)
    read = set()                     # nets some cell reads
    for c in mod["cells"].values():
        for port, d in c.get("port_directions", {}).items():
            if d == "input":
                read.update(b for b in c["connections"][port] if not isinstance(b, str))
    out = {}
    for pn, p in mod["ports"].items():
        if p["direction"] not in ("output", "inout"):
            continue
        others = {b for qn, q in mod["ports"].items() if qn != pn for b in q["bits"]}
        for i, b in enumerate(p["bits"]):
            label = f"{pn}[{i}]" if len(p["bits"]) > 1 else pn
            out[label] = _resolve_output_bit(label, b, nm, drv, pinmap,
                                             pad_read=b in read or b in others)
    return out


# ---- fuse map ---------------------------------------------------------------

def design_mode(outputs):
    """The chip-wide operation mode implied by the outputs (SYN/AC0 are global):
    registered if any output is a flop, else complex if any has a real tri-state
    OE, else simple. One registered/tri-state output pulls the whole chip along."""
    if any(o.registered for o in outputs.values()):
        return "registered"
    if any(o.oe_term is not None for o in outputs.values()):
        return "complex"
    return "simple"


def _invert_reg_feedback(term, reg_pins):
    """Flip the polarity of any literal that reads a registered output pin.
    On the GAL22V10 a registered OLMC feeds its register COMPLEMENT (/Q) back into
    the array, so a literal `Q` is physically connected on the pin's complement
    column and `/Q` on the true column. Parts that feed true Q back (the
    16V8/20V8, which use a dedicated feedback column) leave this attribute unset,
    so no flip is applied there."""
    return [(pin, neg ^ (pin in reg_pins)) for pin, neg in term]


def build_fuses(dev, outputs, pinmap):
    fuses = [0] * dev.TOTAL_FUSES
    mode = design_mode(outputs)
    # Pins whose array feedback carries the COMPLEMENT of the logical output, so a
    # literal reading one of them is column-flipped to still denote the logical Q.
    # On a REGISTERED_FEEDBACK_INVERTED part the array sees /flop -- note the flop,
    # NOT the pad: the S0 XOR is downstream of the register. So an ACTIVE-LOW
    # registered output, whose flop
    # already holds the complement, feeds back the logical value and must NOT be
    # flipped. That is true of any active-low cover abc picks, not just the
    # async-set outputs that force one. A combinational OLMC feeds back from the
    # pad, after the XOR, and is never flipped.
    reg_pins = frozenset(pinmap[s][0] for s, o in outputs.items()
                         if o.registered and not o.inverted)
    flip_fb = reg_pins and getattr(dev, "REGISTERED_FEEDBACK_INVERTED", False)
    for sig, o in outputs.items():
        pin = pinmap[sig][0]
        i = dev.olmc_of_pin(pin)
        if i is None:
            sys.exit(f"assemble: output {sig!r} on pin {pin} is not an OLMC pin "
                     f"({dev.FIRST_OLMC_PIN}..{dev.LAST_OLMC_PIN})")
        if o.registered and o.clock_pin != getattr(dev, "CLOCK_PIN", None):
            sys.exit(f"assemble: registered output {sig!r} is clocked from pin "
                     f"{o.clock_pin}, but the {dev.NAME} register clock is pin "
                     f"{getattr(dev, 'CLOCK_PIN', '?')} (one global clock)")
        if o.registered and o.oe_term is not None and \
                not getattr(dev, "REGISTERED_PER_PIN_OE", False):
            sys.exit(f"assemble: {sig!r} is a registered output with a per-pin "
                     f"tri-state enable, but the {dev.NAME} registered macrocell "
                     f"uses the one global /OE pin, not a per-pin OE. Drive it "
                     f"always-on, or use a GAL22V10.")
        budget = dev.pt_budget(i, mode, o.registered)
        if len(o.terms) > budget:
            extra = ("  (a tri-state output puts the chip in complex mode, which "
                     "costs one PT per output)" if mode == "complex" else "")
            sys.exit(f"assemble: {sig!r} needs {len(o.terms)} product terms but pin "
                     f"{pin} (OLMC {i}) has only {budget}{extra}")
        terms, oe_term = o.terms, o.oe_term
        if flip_fb:
            terms = [_invert_reg_feedback(t, reg_pins) for t in terms]
            if oe_term is not None:
                oe_term = _invert_reg_feedback(oe_term, reg_pins)
        try:
            dev.encode_output(fuses, i, terms, o.inverted, oe_term, mode,
                              o.registered)
        except ValueError as e:                  # e.g. reading back a no-feedback pin
            sys.exit(f"assemble: {sig!r}: {e}")
    _encode_global_control(dev, fuses, outputs, reg_pins, flip_fb, "async_reset",
                           "encode_ar", "async reset", "AR")
    _encode_global_control(dev, fuses, outputs, reg_pins, flip_fb, "sync_preset",
                           "encode_sp", "sync preset", "SP")
    dev.finalize_config(fuses, mode,
                        {dev.olmc_of_pin(pinmap[s][0]) for s in outputs})
    return fuses


def _encode_global_control(dev, fuses, outputs, reg_pins, flip_fb,
                           field, dev_method, what, term_name):
    """Fold every registered output's global control (async reset -> AR, or sync
    preset -> SP) onto the device's single shared product term. The GAL22V10 term
    drives ALL registered macrocells together, so the flops must agree: either none
    carries this control, or they all share the same one (a mismatch would silently
    apply it to the others). A device without the term (16V8/20V8) rejects it."""
    reg_outs = [o for o in outputs.values() if o.registered]
    vals = {tuple(sorted(getattr(o, field))) if getattr(o, field) is not None
            else None for o in reg_outs}
    if vals == {None} or not reg_outs:
        return                                   # no such control in the design
    if len(vals) > 1:
        sys.exit(f"assemble: registered outputs have different {what}s; the global "
                 f"{term_name} term drives every flop together, so they must all "
                 f"share one {what} (or none). Align them, or fold it into a "
                 f"synchronous reset.")
    if not hasattr(dev, dev_method):
        sys.exit(f"assemble: this design uses a {what}, but the {dev.NAME} register "
                 f"has no global {term_name} term. Use a GAL22V10, or a synchronous "
                 f"reset (it folds into the D product terms).")
    term = next(getattr(o, field) for o in reg_outs if getattr(o, field) is not None)
    if flip_fb:
        term = _invert_reg_feedback(term, reg_pins)
    getattr(dev, dev_method)(fuses, term)


def set_signature(dev, fuses, text):
    """Encode an <=8 char label into the 64 signature bits (MSB-first per byte),
    matching GALasm/galette's UES encoding."""
    data = text.encode("ascii", "replace")[:8].ljust(8, b"\x00")
    for i, c in enumerate(data):
        for j in range(8):
            fuses[dev.SIG_BASE + i * 8 + j] = 1 if (c << j) & 0x80 else 0


# ---- JEDEC I/O --------------------------------------------------------------

def fuse_checksum(fuses):
    s = byte = 0
    for k, b in enumerate(fuses):
        if b:
            byte |= 1 << (k % 8)
        if k % 8 == 7:
            s = (s + byte) & 0xFFFF
            byte = 0
    return (s + byte) & 0xFFFF


def emit_jed(dev, fuses, top, device="ATF22V10C", note=()):
    # Free-text design note between STX and the first JEDEC field. Some
    # programmers cross-check the "Device:" line against the selected part and
    # warn "JED file doesn't match the selected device" on a name mismatch, even
    # though the fuse map is identical for GAL22V10 / ATF22V10C -- so stamp the
    # actual target part here (the "C" suffix is required by some programmers).
    # *L addresses are unpadded, matching GALasm.
    body = (f"\x02\n"
            f"synth/gal assembler  (top: {top})\n"
            f"Device:   {device}\n" + "".join(f"{ln}\n" for ln in note) + "\n"
            f"*F0\n*G0\n*QF{dev.TOTAL_FUSES}\n")
    for row in range(dev.NUM_ROWS):
        base = row * dev.NUM_COLS
        bits = fuses[base:base + dev.NUM_COLS]
        if any(bits):
            body += f"*L{base} " + "".join(map(str, bits)) + "\n"
    # Config/signature regions after the array (device-specific layout). The
    # signature line MUST be emitted, not just counted in the checksum, or a
    # reparse sees it as 0 and the *C fuse checksum mismatches.
    for start, end in dev.config_regions():
        body += f"*L{start} " + "".join(str(fuses[i]) for i in range(start, end)) + "\n"
    body += f"*C{fuse_checksum(fuses):04x}\n*\x03"
    fchk = sum(body.encode("latin-1")) & 0xFFFF
    return body + f"{fchk:04x}\n"


def read_jed_fuses(path):
    txt = Path(path).read_text(encoding="latin-1")
    qf = int(re.search(r"\*QF(\d+)", txt).group(1))
    m = re.search(r"\*F(\d)", txt)
    fuses = [int(m.group(1)) if m else 0] * qf
    for mo in re.finditer(r"\*L(\d+)\s+([01\s]+?)(?=\*)", txt):
        start = int(mo.group(1))
        bits = re.sub(r"\s", "", mo.group(2))
        for off, ch in enumerate(bits):
            fuses[start + off] = int(ch)
    return fuses


def diff_fuses(dev, mine, ref):
    """Return list of (index, mine, ref) where they differ, with a region tag."""
    n = min(len(mine), len(ref))
    diffs = []
    for i in range(n):
        if mine[i] != ref[i]:
            if i < dev.ARRAY_SIZE:
                tag = f"array row {i // dev.NUM_COLS} col {i % dev.NUM_COLS}"
            elif i < dev.SIG_BASE:
                tag = f"config bit {i - dev.ARRAY_SIZE}"
            else:
                tag = f"signature bit {i - dev.SIG_BASE}"
            diffs.append((i, mine[i], ref[i], tag))
    return diffs, (len(mine) != len(ref))


# ---- main -------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("json", help="the SOP netlist, <top>.json from front.py")
    ap.add_argument("pins", help="pin map <top>.pins")
    ap.add_argument("--top", required=True)
    ap.add_argument("--sig", help="signature label (default: top, uppercased, <=8 char)")
    ap.add_argument("--device", default="ATF22V10C",
                    help="target device: selects the fuse-map model AND is stamped "
                         "in the JED note (default: ATF22V10C)")
    ap.add_argument("-o", "--out", help="output .jed (default: alongside json)")
    ap.add_argument("--diff", metavar="REF.JED",
                    help="compare fuse array against a reference .jed instead of writing")
    a = ap.parse_args()

    dev = devices.get(a.device)
    pinmap = parse_pins(a.pins)
    mod = load_module(a.json, a.top)
    pinmap = bind_pins(pinmap, mod)
    refuse_cpld_registers(mod, pinmap, dev)
    outputs = extract_outputs(mod, pinmap)
    fuses = build_fuses(dev, outputs, pinmap)
    set_signature(dev, fuses, a.sig if a.sig is not None else a.top.upper())

    mode = design_mode(outputs)
    # "Complex mode" and its 7-PT budget are GLOBAL-MODE (V8) concepts: the V8
    # spends one product term per output on the OE. The 22V10 has no global mode
    # fuses at all -- every OLMC carries its own OE row and keeps its full 8..16
    # PT budget -- so claiming a 7-PT budget there would be a plain falsehood.
    v8_mode = hasattr(dev, "AC0_FUSE")
    banner = {"complex": "  [complex mode: tri-state, 7-PT budget]" if v8_mode
                         else "  [tri-state outputs: per-OLMC OE product term]",
              "registered": "  [registered mode: clock=pin"
                            f"{getattr(dev, 'CLOCK_PIN', '?')}, D-FF outputs]"}
    print(f"assemble: {a.top} -> {dev.NAME}" + banner.get(mode, ""))
    for sig, o in outputs.items():
        i = dev.olmc_of_pin(pinmap[sig][0])
        if o.registered:
            kind = "REG"
            for tag, ctl in (("AR" if not o.async_set else "AS", o.async_reset),
                             ("SP", o.sync_preset), ("OE", o.oe_term)):
                if ctl is not None:
                    kind += f"+{tag}=" + "&".join(("!" if n else "") + f"p{p}"
                                                  for p, n in ctl)
        elif o.oe_term is None:
            kind = "OE=always" if mode != "simple" else ""
        else:
            kind = "OE=" + "&".join(("!" if n else "") + f"p{p}" for p, n in o.oe_term)
        print(f"  {sig:<8} pin {pinmap[sig][0]:>2} OLMC {i}  "
              f"{len(o.terms)}/{dev.pt_budget(i, mode, o.registered)} PT  "
              f"{'active-low' if o.inverted else 'active-high'}  {kind}")

    if a.diff:
        ref = read_jed_fuses(a.diff)
        diffs, lenmismatch = diff_fuses(dev, fuses, ref)
        # report signature separately (cosmetic label, not logic)
        logic_diffs = [d for d in diffs if d[0] < dev.SIG_BASE]
        sig_diffs = [d for d in diffs if d[0] >= dev.SIG_BASE]
        print(f"\ndiff vs {a.diff}: {len(logic_diffs)} logic diffs, "
              f"{len(sig_diffs)} signature diffs"
              + (" (LENGTH MISMATCH)" if lenmismatch else ""))
        for i, m, r, tag in logic_diffs[:40]:
            print(f"  fuse {i:5} ({tag}): mine={m} ref={r}")
        if not logic_diffs:
            print("  ZERO logic diffs — array + config match the oracle. ✓")
        sys.exit(1 if logic_diffs or lenmismatch else 0)

    out = a.out or str(Path(a.json).with_suffix(".jed"))
    Path(out).write_text(emit_jed(dev, fuses, a.top, a.device), encoding="latin-1")
    print(f"\nassemble: wrote {out}")
    report = Path(out).with_name(Path(out).stem + "-fit.txt")
    report.write_text(fitreport.render(
        fitreport.build(dev, a.device, a.top, pinmap, outputs, mode)))
    print(f"assemble: wrote {report}")


if __name__ == "__main__":
    main()
