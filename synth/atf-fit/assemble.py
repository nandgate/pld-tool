#!/usr/bin/env python3
"""The assembler: a placement → a complete ATF15xx fuse map.

Builds the fuse map from prjbureau's **erased-device template**
(``templates/ATF1504AS.jed``, not derived from any fit) plus a *placement*: which
pad feeds which UIM, which macrocell drives which output, and which product-term
crosspoints are connected. ``assemble`` takes the crosspoint columns as given;
``assemble_logic`` has the router choose the switches and derive the columns.

The recipe is expressed in **semantic field values** (``oe_mux=VCC_pt5``,
``xor_b`` inversion, …), not raw fuse copies. ``test/test_assemble.py`` checks
the hand-placed inverter against its RTL.
"""

import argparse
import os
import sys
from pathlib import Path

import jesd
import router
from model import (Device, replace_field, PIN_ATTR_FIELD, DEVICE_OPTION_FIELD,
                   DEVICE_OPTION_DEFAULT)

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"


def template_for(dev):
    """The vendored erased-device JEDEC for ``dev`` (pristine, not from a fit)."""
    path = TEMPLATES / f"{dev.name}.jed"
    if not path.is_file():
        raise FileNotFoundError(
            f"no erased-device template for {dev.name} at {path} -- "
            f"have {sorted(p.stem for p in TEMPLATES.glob('*.jed'))}")
    return path

# --- the recovered field recipe (semantic, device-family constants) ----------

# Macrocell config when its pad feeds the array as an input (also the state the
# fitter leaves JTAG pads in, JTAG being default-on).
INPUT_PAD_CONFIG = {
    "storage": "dff", "pt5_func": "oe", "xor_a_mux": "VCC_pt2",
    "cas_mux": "sum", "pt3_mux": "ar", "pt4_mux": "clk_ce", "pt5_mux": "as_oe",
}

# Macrocell config for a combinational, always-driven output pad. Inversion of
# the sum term is the template default (xor_b_mux=VCC_pt12, xor_invert=on), so a
# plain (non-inverting) output would additionally clear those — not needed here.
OUTPUT_COMB_CONFIG = {
    "slew_rate": "fast", "pt_power": "on", "storage": "dff",
    "pt3_mux": "ar", "pt4_mux": "clk_ce", "pt5_mux": "as_oe",
    "oe_mux": "VCC_pt5",
}

# Macrocell config for a registered (D-FF) output: the sum feeds the register D,
# the pad drives the register Q (``o_mux=sync``), clocked from a global clock net
# (``gclk_mux``, set per-output from the clock pin). Differs from the
# combinational config in o_mux/fb_mux/dfast_mux/pt4_func + the clock.
REGISTERED_OUTPUT_CONFIG = {
    "slew_rate": "fast", "pt_power": "on", "storage": "dff",
    "pt4_func": "ce", "pt3_mux": "ar", "pt5_mux": "as_oe",
    "fb_mux": "sync", "oe_mux": "VCC_pt5", "o_mux": "sync", "dfast_mux": "pad",
}

# Macrocell config for a **buried register** (a D-FF driving no pad, only its
# MC feedback), as the field delta from the erased template — cleaner than the
# driven-output config because the pad-side muxes (o_mux, dfast_mux, slew_rate) stay at their template
# defaults (comb / pt2 / slow) since no pad is driven. The register's Q reaches
# the array through `fb_mux=sync`; `oe_mux=VCC_pt5` "enables" an unbonded pad
# harmlessly -- on a BONDED pad step 6 of `assemble` turns it off, or it would
# drive a spare pin. Clock (`gclk_mux`) and any async reset are added per placement.
BURIED_REGISTER_CONFIG = {
    "pt_power": "on", "storage": "dff", "pt4_func": "ce", "pt5_func": "oe",
    "pt3_mux": "ar", "pt5_mux": "as_oe", "fb_mux": "sync", "oe_mux": "VCC_pt5",
}

# Macrocell config for a **buried combinational node**: a macrocell that computes a
# sum-of-products, drives no package pin, and whose result reaches the array only
# through its `MC<n>_FB` feedback — the way a shared sub-expression is computed once
# and read by several cones.
# (`designs/shared2`: a wide `c` read by 8 consumers, with every general-purpose
# I/O occupied.)
#
# It is `OUTPUT_COMB_CONFIG` minus `slew_rate` (the pad is unused, so the template's
# `slow` stands) plus `pt5_func=oe` — exactly how BURIED_REGISTER_CONFIG relates to
# REGISTERED_OUTPUT_CONFIG. `oe_mux=VCC_pt5` "enables" a no-connect pad harmlessly
# (on a bonded pad step 6 of `assemble` turns it off),
# and `fb_mux`/`o_mux` stay at the template's `comb`, which is what carries the sum
# out onto the feedback.
BURIED_COMB_CONFIG = {
    "pt_power": "on", "storage": "dff", "pt5_func": "oe",
    "pt3_mux": "ar", "pt4_mux": "clk_ce", "pt5_mux": "as_oe",
    "oe_mux": "VCC_pt5",
}

# Macrocell config for a **cascade expander**: a macrocell whose five product
# terms are summed and pushed onto the cascade chain into MC(n+1), instead of out
# its own output path (`designs/wide6`, `designs/wide11`). The field delta from
# the erased template.
#
# `cas_mux=sum` and `xor_a_mux=VCC_pt2` are the SAME physical fuse: a macrocell's
# sum goes either to its own XOR/output path or onto the chain, never both. Setting
# `cas_mux` alone is therefore enough (and writing both would be redundant, not
# additive).
#
# pt3/pt4/pt5_mux do not appear here because the erased template already defaults
# them to `sum` — an expander wants all five terms summed, which is exactly the
# default. `_release_pterms_into_sum` sets them explicitly anyway; same value.
CASCADE_EXPANDER_CONFIG = {
    "cas_mux": "sum", "pt5_func": "oe", "pt_power": "on", "storage": "dff",
}

# An expander on an UNBONDED pad also gets `oe_mux=VCC_pt5` (harmless — it
# "enables" a no-connect). On a BONDED pad `oe_mux` stays at the template's GND:
# the expander borrows the macrocell but must never drive that package pin.
CASCADE_EXPANDER_UNBONDED = {"oe_mux": "VCC_pt5"}


# -- XOR self-toggle (T-flip-flop via the macrocell XOR) ---------------------
#
# A counter bit is `q_next = q ⊕ E` (E = the increment enable / carry). Realized in
# 2-level SOP the "stay" half `q & ~E` is a wide OR that explodes the term count.
# The macrocell XOR erases that: its B input can be the flop's own ~Q
# (`xor_b_mux=ff_qn`), so with the sum carrying E the register D becomes `E ⊕ Q`
# in **one product term**, no cascade.
#
# The only delta from a normal registered output (xor_b=VCC_pt12, xor_invert=on
# ⇒ D=sum) is xor_b_mux VCC_pt12→ff_qn. With VCC_pt12 = VCC(1) and the
# registered default xor_invert=on,
#   D = sum ⊕ ff_qn ⊕ 1 = E ⊕ ~Q ⊕ 1 = E ⊕ Q  ✓ (toggle).
# `_xor_invert_for_toggle` holds that choice.
XOR_SELF_TOGGLE_CONFIG = {"xor_b_mux": "ff_qn"}


def _xor_invert_for_toggle():
    """The xor_invert value that makes `D = E ⊕ Q` under the VCC_pt12=VCC model:
    the registered default, 'on' (see XOR_SELF_TOGGLE_CONFIG)."""
    return "on"


# -- product-term capacity ---------------------------------------------------
#
# A macrocell's sum does NOT get a flat five product terms. PT3/PT4/PT5 are
# SHARED between the sum and the async-reset / clock-enable / output-enable
# functions, selected by pt3_mux/pt4_mux/pt5_mux:
#
#     sum capacity = 2 + (pt3_mux==sum) + (pt4_mux==sum) + (pt5_mux==sum)
#
# PT1/PT2 always reach the sum. Each of PT3/PT4/PT5 reaches it only when its mux
# says `sum`; otherwise the PT is spent on that function (and the configs above
# park it there, which is a don't-care when the function is unused).
#
# They are released into the sum one at a time, only as needed: a 1-2 PT cone
# parks all three; `designs/maj3` (3 PT) releases PT3; `designs/wide6`'s 5-PT
# cascade expander releases all three. So: a PT mux goes to `sum` exactly when
# the cover needs that PT, and otherwise keeps the parked value from the cell's
# base config.
#
# Getting this wrong is silent and severe: with PT3 parked at `ar`, a third
# product term drives the async reset instead of ORing into the sum, so the
# macrocell computes the wrong function on silicon while the fuse map still
# "looks" like it holds a 3-term cover.
PT_SUM_MUX = {"PT3": "pt3_mux", "PT4": "pt4_mux", "PT5": "pt5_mux"}


def _apply_expanders(fuses, dev, expanders):
    """Configure a cell's cascade expanders and load their product terms.

    Each expander sums its own five terms *plus* whatever arrives on the chain
    from below, and pushes the result up to MC(n+1) — so the chain accumulates and
    the consumer needs no cascade config at all."""
    for exp in expanders or []:
        mc = exp["mc"]
        for key, name in CASCADE_EXPANDER_CONFIG.items():
            set_mc_field(fuses, dev, mc, key, name)
        if not exp.get("drives_pad"):
            for key, name in CASCADE_EXPANDER_UNBONDED.items():
                set_mc_field(fuses, dev, mc, key, name)
        for pt, cols in exp["pterm_cols"].items():
            set_pterm(fuses, dev, mc, pt, cols)
        _release_pterms_into_sum(fuses, dev, mc, set(exp["pterm_cols"]))


def _release_pterms_into_sum(fuses, dev, mc, pterm_names):
    """Steer each of PT3/PT4/PT5 that the cover actually uses into the sum.

    ``pterm_names`` is the set of PT rows carrying cover terms (an OE term on PT5
    must NOT be included — it is not part of the sum)."""
    for pt, field in PT_SUM_MUX.items():
        if pt in pterm_names:
            set_mc_field(fuses, dev, mc, field, "sum")


# Clock pin -> global clock net. Each net is already sourced from its natural
# clock pad in the erased template (GCLK1<-C1/pin37, GCLK2<-C2/pin40,
# GCLK3<-M64/pin35), so selecting the net needs no global fuse change.
CLOCK_PIN_TO_GCLK = {37: "GCLK1", 40: "GCLK2", 35: "GCLK3"}

# Device-global fuses the fitter sets on every fit.
DEVICE_GLOBAL_CONFIG = {"termination": "high_z", "arming_switch": "armed"}

# JTAG pads, configured as input pads because JTAG is enabled by default.
# Derived from the database, NOT a constant: these are MC8/32/48/56 on the
# ATF1504AS but MC4/9/20/25 on the ATF1502AS, and a hardcoded list is how the
# first ATF1502AS fit died (KeyError 'MC48' -- a part with 32 macrocells).
def jtag_pad_macrocells(dev):
    """The four macrocells behind the TDI/TMS/TCK/TDO pads, in MC order."""
    pads = {dev._d["specials"][f] for f in ("TDI", "TMS", "TCK", "TDO")}
    return sorted((n for n, m in dev._d["macrocells"].items()
                   if m.get("pad") in pads),
                  key=lambda n: int(n[2:]))


# --- primitive fuse setters over the model -----------------------------------

def set_mc_field(fuses, dev, mc, key, name):
    field = dev._d["macrocells"][mc][key]
    replace_field(fuses, field, field["values"][name])


def set_config_field(fuses, dev, key, name):
    field = dev._d["config"][key]
    replace_field(fuses, field, field["values"][name])


def set_global_field(fuses, dev, net, key, name):
    """Set a device-global net field (``globals.<net>.<key>``), e.g. the GCLR/
    GCLK/GOE polarity or mux."""
    field = dev._d["globals"][net][key]
    replace_field(fuses, field, field["values"][name])


def set_switch(fuses, dev, sw, name):
    mux = dev._d["switches"][sw]["mux"]
    replace_field(fuses, mux, mux["values"][name])


def set_pterm(fuses, dev, mc, pt, connected_cols):
    """A used product term: all crosspoints open (1) except the connected
    columns, which are driven (0). (Erased template leaves unused PTs all-0.)"""
    a, b = dev._d["macrocells"][mc]["pterm_ranges"][pt]
    for i in range(a, b):
        fuses[i] = 1
    for col in connected_cols:
        fuses[a + col] = 0


def pad_to_mc(dev):
    return {mc["pad"]: name for name, mc in dev._d["macrocells"].items()}


# --- the assembler ------------------------------------------------------------

def assemble(dev, placement, template_fuses=None):
    """Return a fuse list for ``placement`` on ``dev``."""
    fuses = list(template_fuses if template_fuses is not None
                 else jesd.read_jed(template_for(dev).read_bytes())[0])
    p2m = pad_to_mc(dev)

    # 1. device-global setup (JTAG on, etc.)
    for key, name in DEVICE_GLOBAL_CONFIG.items():
        set_config_field(fuses, dev, key, name)
    # A JTAG pad is reserved, but the macrocell BEHIND it is ordinary logic and may
    # hold a buried cell. Only the ones
    # left over get the input-pad config — a cell placed here is configured by
    # step 4/5 instead, and step 6 makes sure its driver never turns on.
    carrying_logic = {spec["mc"] for spec in placement.get("outputs", {}).values()}
    carrying_logic |= {spec["mc"] for spec in placement.get("nodes", {}).values()}
    carrying_logic |= {fb["mc"] for fb in placement.get("foldbacks", [])}
    for spec in list(placement.get("outputs", {}).values()) \
            + list(placement.get("nodes", {}).values()):
        carrying_logic |= {e["mc"] for e in spec.get("expanders") or []}
    for mc in jtag_pad_macrocells(dev):
        if mc in carrying_logic:
            continue
        for key, name in INPUT_PAD_CONFIG.items():
            set_mc_field(fuses, dev, mc, key, name)

    # 2. inputs: route the pad into the array; a plain input also gets the
    # input-pad macrocell config, while a *feedback* pad (an output read back
    # into the array) keeps its own output-macrocell config — only the UIM route
    # is added, and fb_mux=sync (set on the output) makes the pad-net carry Q.
    # A *dedicated-input* pad (the clr/clk pins used as an array source, e.g. an
    # async-set signal feeding PT5) has no macrocell at all, so there is nothing to
    # configure — only the UIM switch is set.
    for sig, spec in placement.get("inputs", {}).items():
        mc = p2m.get(spec["pad"])
        # An input pad whose macrocell ALSO carries buried logic keeps its own
        # cell config — writing INPUT_PAD_CONFIG over it would park the sum
        # (xor_a_mux=VCC_pt2) and destroy the logic. The pad still feeds the array
        # through the UIM switch below, which is what makes it an input; the
        # driver is forced off at the end of this function so it cannot fight the
        # external signal (see `_buried_macrocells`).
        if not spec.get("feedback") and mc is not None and mc not in carrying_logic:
            for key, name in INPUT_PAD_CONFIG.items():
                set_mc_field(fuses, dev, mc, key, name)
        set_switch(fuses, dev, spec["uim"], f"{spec['pad']}_PAD")

    # 2b. macrocell-feedback routes: point each matched UIM switch at the buried
    # node's ``MC<n>_FB`` feedback (its macrocell is configured in step 4).
    for sw, src in placement.get("mc_fb_switches", {}).items():
        set_switch(fuses, dev, sw, src)

    # 2c. device options (`set <option> <value>` in the `.pins`): whole-chip
    # config fields, not per-macrocell ones — see `model.DEVICE_OPTION_FIELD`.
    # An option the `.pins` does not set takes `model.DEVICE_OPTION_DEFAULT`
    # (the keeper: on).
    for opt, val in {**DEVICE_OPTION_DEFAULT, **(placement.get("options") or {})}.items():
        if opt not in DEVICE_OPTION_FIELD:
            continue                    # a packer-side option; nothing to set here
        field, on, off = DEVICE_OPTION_FIELD[opt]
        set_config_field(fuses, dev, field, on if val == "on" else off)

    # 2d. global output-enable nets: point each allocated GOE at whatever drives
    # it -- a pad (`E1_PAD`) or a macrocell feedback (`MC11_FB`; see
    # `tests/goefb`). `invert` is left `off`:
    # any inversion the enable needs is folded into the cell that computes it, by
    # the macrocell XOR, exactly as for any other cone. Using the net's polarity
    # fuse instead would put the same choice in two places.
    for _sig, (net, src) in sorted((placement.get("goe") or {}).items()):
        set_global_field(fuses, dev, net, "mux", src)
        set_global_field(fuses, dev, net, "invert", "off")

    # 3. outputs: configure the driving macrocell + set its product terms
    for sig, spec in placement.get("outputs", {}).items():
        mc = spec["mc"]
        if spec.get("registered"):
            for key, name in REGISTERED_OUTPUT_CONFIG.items():
                set_mc_field(fuses, dev, mc, key, name)
            _apply_storage(fuses, dev, mc, spec["registered"])
            _apply_clock_reset(fuses, dev, mc, spec["registered"])
        else:
            for key, name in OUTPUT_COMB_CONFIG.items():
                set_mc_field(fuses, dev, mc, key, name)
        # `.pins` pin attributes: one per-macrocell field each, applied AFTER the
        # config template so they override its defaults (the template sets
        # `slew_rate=fast`, which `slew=slow` must be able to replace). The field
        # and value for each attribute live in `model.PIN_ATTR_FIELD`.
        for attr in spec.get("attrs", []):
            field, value = PIN_ATTR_FIELD[attr]
            set_mc_field(fuses, dev, mc, field, value)
        # macrocell XOR-invert: out = ~sum when the design inverts this output.
        if spec.get("invert"):
            set_mc_field(fuses, dev, mc, "xor_invert", "off")
        # XOR self-toggle: D = sum ⊕ Q (the sum carries the enable E); needs a
        # registered cell (the ff_qn feedback is the flop's own ~Q).
        if spec.get("toggle"):
            for key, name in XOR_SELF_TOGGLE_CONFIG.items():
                set_mc_field(fuses, dev, mc, key, name)
            set_mc_field(fuses, dev, mc, "xor_invert", _xor_invert_for_toggle())
        # tri-state: PT5 becomes the output-enable product term (else OE = VCC).
        if spec.get("oe_cols") is not None:
            set_mc_field(fuses, dev, mc, "pt5_func", "oe")
            set_pterm(fuses, dev, mc, "PT5", spec["oe_cols"])
        # tri-state on a GLOBAL net instead: `oe_mux` names one of the six GOEs,
        # and PT5 stays in the sum.
        if spec.get("oe_goe"):
            set_mc_field(fuses, dev, mc, "oe_mux", spec["oe_goe"])
        # async set ($_DFF_PP1_): PT5 becomes the async-set product term. Mutually
        # exclusive with an OE term — PT5 is one product term (the packer buries
        # async-set registers, so a driven pad never reaches here with aset_cols).
        _apply_async_set(fuses, dev, mc, spec.get("oe_cols"), spec.get("aset_cols"))
        # product-term clock: PT4 becomes the clock (register clocked off an array
        # signal, not a global clock net).
        _apply_ptclk(fuses, dev, mc, spec.get("ptclk_cols"))
        # clock enable: PT4 becomes the enable term (the register holds while it
        # is false). Same row as the PT clock, so `pack` never emits both.
        _apply_ptce(fuses, dev, mc, spec.get("ce_cols"))
        # general 2-input XOR: PT2 becomes the XOR's second operand (sum ⊕ PT2).
        _apply_xor_pt(fuses, dev, mc, spec.get("xor_pt_cols"), spec.get("invert"))
        for pt in spec.get("pterms", []):
            set_pterm(fuses, dev, mc, pt["pt"], pt["cols"])
        # ...and let the cover's PT3/PT4/PT5 actually reach the sum.
        _release_pterms_into_sum(fuses, dev, mc,
                                 {pt["pt"] for pt in spec.get("pterms", [])})
        # a cone too wide for one macrocell spills onto the cascade chain below it
        _apply_expanders(fuses, dev, spec.get("expanders"))

    # 4. buried nodes: configure the macrocell as a pinless cell whose result
    # reaches the array only through its MC feedback (no pad driver).
    for sig, spec in placement.get("nodes", {}).items():
        mc = spec["mc"]
        if spec.get("registered"):
            for key, name in BURIED_REGISTER_CONFIG.items():
                set_mc_field(fuses, dev, mc, key, name)
            _apply_storage(fuses, dev, mc, spec["registered"])
            _apply_clock_reset(fuses, dev, mc, spec["registered"])
        else:
            for key, name in BURIED_COMB_CONFIG.items():
                set_mc_field(fuses, dev, mc, key, name)
        if spec.get("invert"):
            set_mc_field(fuses, dev, mc, "xor_invert", "off")
        if spec.get("toggle"):
            for key, name in XOR_SELF_TOGGLE_CONFIG.items():
                set_mc_field(fuses, dev, mc, key, name)
            set_mc_field(fuses, dev, mc, "xor_invert", _xor_invert_for_toggle())
        # async set ($_DFF_PP1_) on a buried register: PT5 = the set product term.
        _apply_async_set(fuses, dev, mc, None, spec.get("aset_cols"))
        # product-term clock on a buried register: PT4 = the clock.
        _apply_ptclk(fuses, dev, mc, spec.get("ptclk_cols"))
        # clock enable: PT4 becomes the enable term (the register holds while it
        # is false). Same row as the PT clock, so `pack` never emits both.
        _apply_ptce(fuses, dev, mc, spec.get("ce_cols"))
        # general 2-input XOR: PT2 becomes the XOR's second operand (sum ⊕ PT2).
        _apply_xor_pt(fuses, dev, mc, spec.get("xor_pt_cols"), spec.get("invert"))
        for pt in spec.get("pterms", []):
            set_pterm(fuses, dev, mc, pt["pt"], pt["cols"])
        _release_pterms_into_sum(fuses, dev, mc,
                                 {pt["pt"] for pt in spec.get("pterms", [])})
        _apply_expanders(fuses, dev, spec.get("expanders"))

    # 5. foldback publishers: a macrocell's PT1 is published on the block-local
    # `MC<n>_FLB` column (pt1_mux=flb) instead of joining its own sum, so any
    # product term in the block reads the wide AND as a single literal — the
    # fabric's only logic-SHARING mechanism (see test/test_foldback_writer.py).
    #
    # A DUAL-PURPOSE publisher shares an output/node macrocell (that cell keeps its
    # own job on PT2-PT5; only PT1 is spent, which the solver keeps free). A
    # DEDICATED publisher owns its macrocell — it needs a valid buried base config
    # (its own sum is unused, so the shape mirrors a buried combinational node,
    # `oe_mux=VCC_pt5` "driving" only a no-connect pad).
    configured = {spec["mc"] for spec in placement.get("outputs", {}).values()}
    configured |= {spec["mc"] for spec in placement.get("nodes", {}).values()}
    for fb in placement.get("foldbacks", []):
        mc = fb["mc"]
        if mc not in configured:
            for key, name in BURIED_COMB_CONFIG.items():
                set_mc_field(fuses, dev, mc, key, name)
        set_mc_field(fuses, dev, mc, "pt1_mux", "flb")
        set_pterm(fuses, dev, mc, "PT1", fb["pt1_cols"])

    # 6. Safety net: the output driver on a JTAG pad is NEVER enabled. A buried
    # cell placed on one of these macrocells arrives here with the ordinary buried
    # config, whose `oe_mux=VCC_pt5` would drive the pad — and that pad is a live
    # JTAG pin. Forcing GND here makes it impossible to get wrong from any path
    # (node, dedicated publisher, or expander).
    for mc in jtag_pad_macrocells(dev):
        set_mc_field(fuses, dev, mc, "oe_mux", "GND")

    # Same rule for a design INPUT pad whose macrocell carries buried logic: the
    # pin is driven from outside, so this macrocell must never drive it. Buried
    # configs set `oe_mux=VCC_pt5` (fine on an unbonded cell, a short on a bonded
    # input), so force GND unconditionally — belt and braces, from whichever path
    # placed the cell.
    #
    # `placement["inputs"]` is the ROUTED list, keyed by UIM switch — it only
    # holds pads some product term actually reads. A pad used solely as a GLOBAL
    # CLOCK or GLOBAL CLEAR never takes a UIM switch (those nets bypass the array),
    # so it is absent here while still being an externally driven pin. Keying the
    # guard off the routed list alone would miss exactly that case and leave the
    # macrocell driving the pin. `input_pads` carries every DECLARED input pad,
    # routed or not.
    declared = set(placement.get("input_pads", ()))
    for pad in declared | {spec["pad"] for spec in placement.get("inputs", {}).values()
                           if not spec.get("feedback")}:
        mc = p2m.get(pad)
        if mc is not None and mc in carrying_logic:
            set_mc_field(fuses, dev, mc, "oe_mux", "GND")

    # And for a SPARE pin: a buried cell (node, dedicated publisher, expander)
    # behind a bonded pad the design does not declare as an output. The buried
    # configs' `oe_mux=VCC_pt5` is harmless only on an UNBONDED pad; on a bonded
    # one it drives a pin nobody asked for -- contention with whatever holds that
    # pin (the TL866 socket parks spare pins low). The register still reaches
    # the array through `MC<n>_FB`, exactly as on a JTAG pad.
    outputs = {spec["mc"] for spec in placement.get("outputs", {}).values()}
    for mc in carrying_logic - outputs:
        if dev._d["macrocells"][mc].get("pad") in dev.pinmap:
            set_mc_field(fuses, dev, mc, "oe_mux", "GND")

    return fuses


def _apply_async_set(fuses, dev, mc, oe_cols, aset_cols):
    """Put a ``$_DFF_PP1_`` async-set on the macrocell's PT5 (``pt5_func=as`` plus
    the set product term). No-op when the cell has no async set. ``gclr_mux`` stays
    at the template default (GND) — the set does not touch the global-clear net.

    PT5 is a single product term shared with the output-enable, so async-set and a
    *tri-state* OE cannot coexist on one macrocell; the packer buries that case, so
    ``oe_cols`` is expected to be None here.

    An **always-driven** pad is a different matter and needs nothing extra: the
    base config already selects ``oe_mux=VCC_pt5``, whose meaning is fixed by
    ``pt5_func`` — PT5 when that is ``oe``, plain VCC when it is ``as``. So setting
    ``pt5_func=as`` here leaves the output permanently enabled while PT5 carries
    the set term."""
    if aset_cols is None:
        return
    if oe_cols is not None:
        raise ValueError(f"{mc}: async-set and tri-state OE both claim PT5")
    set_mc_field(fuses, dev, mc, "pt5_func", "as")
    set_pterm(fuses, dev, mc, "PT5", aset_cols)


def _apply_storage(fuses, dev, mc, registered):
    """Pick the macrocell's storage element: a D flip-flop, or -- for a
    ``$_DLATCH_P_`` (``registered['latch']``) -- a transparent latch.

    ``storage`` is a SINGLE fuse with exactly two values, and it is the ONLY
    difference between the two: everything the register config already writes
    (``o_mux``/``fb_mux=sync``, the clock path, ``pt4_func``, the OE) is the same
    for a latch.

    The ERASED state of this fuse decodes as ``latch``, so the config
    templates write ``dff`` explicitly and this must too -- a latch that got its
    value by omission would be indistinguishable from an unconfigured cell, and
    a survey of the device would be meaningless.
    """
    set_mc_field(fuses, dev, mc, "storage",
                 "latch" if registered.get("latch") else "dff")


def _apply_clock_reset(fuses, dev, mc, registered):
    """Select a registered macrocell's clock, and — for an async reset — the
    global-clear per-MC mux plus the GCLR net polarity. Shared by driven outputs
    and buried register nodes.

    A global clock (``gclk``) is a per-MC ``gclk_mux`` select; a product-term clock
    (``ptclk``) instead takes PT4 (:func:`_apply_ptclk`) and leaves ``gclk_mux`` at
    the template default (a don't-care once ``pt4_func=clk``)."""
    if "gclk" in registered:
        set_mc_field(fuses, dev, mc, "gclk_mux", registered["gclk"])
        # A negedge register. The polarity belongs to the NET,
        # not the macrocell, so this writes the same fuse for every register on
        # it -- idempotent by construction. `pack._check_clock_polarity` has
        # already refused a design that wants both edges of one net.
        if registered.get("clock_invert"):
            set_global_field(fuses, dev, registered["gclk"], "invert", "on")
    ar = registered.get("async_reset")
    if ar:
        set_mc_field(fuses, dev, mc, "gclr_mux", "GCLR")
        set_global_field(fuses, dev, "GCLR", "invert",
                         "on" if ar["active_low"] else "off")


def _apply_ptclk(fuses, dev, mc, ptclk_cols):
    """Clock a macrocell off a product term: PT4 becomes the clock (``pt4_func=clk``,
    ``pt4_mux=clk_ce``) with ``ptclk_cols`` its crosspoint. No-op when the cell uses
    a global clock. PT4 leaves the sum, so the solver docks it from the cell's
    capacity (``_uses_pt4``)."""
    if ptclk_cols is None:
        return
    set_mc_field(fuses, dev, mc, "pt4_func", "clk")
    set_mc_field(fuses, dev, mc, "pt4_mux", "clk_ce")
    set_pterm(fuses, dev, mc, "PT4", ptclk_cols)


def _apply_xor_pt(fuses, dev, mc, xor_pt_cols, invert):
    """General two-input XOR: PT2 leaves the sum and becomes the macrocell XOR's
    second operand, so the cell computes ``sum ⊕ PT2``.

    **Two fuses, both required.** ``pt2_mux=xor`` alone does NOT give an XOR —
    it takes PT2 out of the sum and, with ``xor_invert=on``, simply DROPS it, so
    the cell silently computes ``sum`` and a product term of logic vanishes with
    no error anywhere. ``xor_invert=off`` is what routes PT2 into the XOR's B
    input. Authority: /opt/prjbureau/docs/options/logic.rst ("PT1/PT2 routing
    group") and the 32-combination hardware sweep in
    /opt/prjbureau/notes/xor.txt.

    Because ``xor_invert`` is spent enabling the XOR, this form cannot ALSO
    invert the output — complement the sum's cover instead. Asserted, not
    silently ignored.
    """
    if xor_pt_cols is None:
        return
    if invert:
        raise AssertionError(
            f"{mc}: xor_pt and invert both requested, but they are the same fuse "
            "(xor_invert). Complement the cover instead of setting invert.")
    set_mc_field(fuses, dev, mc, "pt2_mux", "xor")
    set_mc_field(fuses, dev, mc, "xor_invert", "off")
    set_pterm(fuses, dev, mc, "PT2", xor_pt_cols)


def _apply_ptce(fuses, dev, mc, ce_cols):
    """Give a macrocell a real CLOCK ENABLE on PT4 (``pt4_func=ce``,
    ``pt4_mux=clk_ce``): while that product term is false the register holds its Q,
    and the hold costs the cover nothing.

    Same physical row as :func:`_apply_ptclk`, differing only in ``pt4_func`` —
    ``ce`` (0) here, ``clk`` (1) there — so a macrocell has one or the other and
    never both. ``pt4_func`` is already ``ce`` in the registered configs above, but
    it is written explicitly: what actually turns the enable ON is ``pt4_mux``
    leaving its default ``sum``, and pairing the two here keeps that legible.
    PT4 leaves the sum, so the solver docks it from capacity (``_uses_pt4``)."""
    if ce_cols is None:
        return
    set_mc_field(fuses, dev, mc, "pt4_func", "ce")
    set_mc_field(fuses, dev, mc, "pt4_mux", "clk_ce")
    set_pterm(fuses, dev, mc, "PT4", ce_cols)


def _ce_lit(spec):
    """The clock-enable product term ``[(sig, pol), ...]`` of a registered cell,
    or ``[]``. Realized on PT4 as ``pt4_func=ce``; the register captures D only
    while every literal holds."""
    ce = (spec.get("registered") or {}).get("ce")
    return [tuple(lit) for lit in ce["term"]] if ce else []


def _aset_lit(spec):
    """The single set-condition literal ``[(sig, pol)]`` for an async-set (PP1)
    register, or ``[]``. Realized on PT5 as ``pt5_func=as``; ``active_low`` means
    the set fires when the pin is low, i.e. the literal is used complemented."""
    aset = (spec.get("registered") or {}).get("async_set")
    if not aset:
        return []
    return [(aset["sig"], "N" if aset["active_low"] else "P")]


def _ptclk_lit(spec):
    """The clock literal ``[(sig, 'P')]`` for a product-term-clocked register, or
    ``[]``. Realized on PT4 as ``pt4_func=clk``; synth_atf legalizes to posedge, so
    the clock is used true (positive polarity)."""
    ptclk = (spec.get("registered") or {}).get("ptclk")
    return [(ptclk["sig"], "P")] if ptclk else []


def assemble_logic(dev, placement, template_fuses=None):
    """Assemble from a *logic-level* placement, letting the router pick UIM
    switches and derive crosspoint columns.

    ``placement``:
      ``inputs``    : ``{signal: source}``  plain array inputs (pad → input MC).
      ``feedbacks`` : ``{signal: source}``  output signals read back into the
                      array (the output's own pad, carrying its registered Q);
                      routed but not reconfigured as an input pad.
      ``outputs``   : ``{signal: {"mc": MC, "pterms": {PT: [(signal, pol), ...]},
                      "registered": ..., "invert": ..., "oe": ...}}`` — ``pol``
                      in ``{"P","N"}``, the literals covering each product term.
      ``nodes``     : same shape as ``outputs`` but **buried** — the macrocell
                      drives no pad, only its ``MC<n>_FB`` feedback (already
                      listed in ``feedbacks``). No ``oe``.

    A product-term literal may reference a plain input, an output feedback, or a
    buried node feedback; the router matches every referenced source to a UIM
    switch **in that cell's block** and converts ``(switch, polarity)`` to a
    column. Returns the fuses.
    """
    outputs = placement.get("outputs", {})
    nodes = placement.get("nodes", {})
    foldbacks = placement.get("foldbacks", {})
    fb_block = {name: dev._d["macrocells"][spec["mc"]]["block"]
                for name, spec in foldbacks.items()}

    def source_of(sig):
        if sig in placement.get("inputs", {}):
            return placement["inputs"][sig], False
        if sig in placement.get("feedbacks", {}):
            return placement["feedbacks"][sig], True
        raise KeyError(f"literal {sig!r} is neither an input nor a feedback")

    # Group referenced sources by the block each cell (output or buried node)
    # lives in. A foldback reference is NOT a UIM source — it reads the block-local
    # `MC<n>_FLB` column directly — so it takes no switch; it only demands that its
    # publisher live in the reading cell's own block (foldback is block-local).
    per_block = {}          # block -> set(source)
    cell_block = {}         # cell signal -> block
    feedback_src = set()    # sources that are feedbacks (pad or MC_FB)

    def demand_literal(block, in_sig):
        if in_sig in fb_block:
            if fb_block[in_sig] != block:
                raise router.RouteError(
                    f"foldback {in_sig} published in block {fb_block[in_sig]} "
                    f"cannot be read from block {block} (foldback is block-local)")
            return
        src, is_fb = source_of(in_sig)
        per_block.setdefault(block, set()).add(src)
        if is_fb:
            feedback_src.add(src)

    for sig, spec in {**outputs, **nodes}.items():
        block = dev._d["macrocells"][spec["mc"]]["block"]
        cell_block[sig] = block
        lit_groups = (list(spec.get("pterms", {}).values())
                      + [spec.get("oe") or [], _aset_lit(spec), _ptclk_lit(spec),
                         _ce_lit(spec), spec.get("xor_pt") or []])
        # A cascade expander lives in its consumer's block (the chain never leaves
        # one), so its literals are routed as part of that same block's demand.
        for exp in spec.get("expanders") or []:
            lit_groups.extend(exp["pterms"].values())
        for pt_lits in lit_groups:
            for in_sig, _pol in pt_lits:
                demand_literal(block, in_sig)
    # A publisher's own PT1 literals are ordinary UIM sources in its block.
    for name, spec in foldbacks.items():
        for in_sig, _pol in spec["pterm"]:
            demand_literal(fb_block[name], in_sig)

    # Route each block independently; map (block, source) -> switch.
    routes = {}
    for block, srcs in per_block.items():
        for src, sw in router.route(dev, block, srcs).items():
            routes[(block, src)] = sw

    def column_for(block, in_sig, pol):
        """Crosspoint column for one literal in ``block`` — a UIM source (via its
        matched switch) or a block-local foldback read (``MC<n>_FLB``).

        A foldback is read in one sense only. That sense is the **complement** of
        the published cube: the column carries `~(l1 & … & lk)`, so the literal
        `(fb, 'P')` means the OR `~l1 | … | ~lk`. There is no second column giving
        the cube itself, which is why the packer publishes the De Morgan dual of
        the OR it wants (`pack.publish_foldback`).
        """
        if in_sig in fb_block:
            if pol != "P":
                raise ValueError(f"foldback literal {in_sig} must be true (P); the "
                                 "foldback column has only the one sense (the "
                                 "complement of the published cube)")
            return router.feedback_column(dev, block, foldbacks[in_sig]["mc"])
        src, _ = source_of(in_sig)
        return router.column(dev, block, routes[(block, src)], pol)

    def lower_pterms(sig, spec):
        block = cell_block[sig]
        pterms = []
        for pt, lits in spec.get("pterms", {}).items():
            cols = [column_for(block, in_sig, pol) for in_sig, pol in lits]
            pterms.append({"pt": pt, "cols": sorted(cols)})
        return pterms

    def lower_expanders(sig, spec):
        block = cell_block[sig]
        out = []
        for exp in spec.get("expanders") or []:
            cols_by_pt = {}
            for pt, lits in exp["pterms"].items():
                cols_by_pt[pt] = sorted(column_for(block, s, p) for s, p in lits)
            out.append({"mc": exp["mc"], "pterm_cols": cols_by_pt,
                        "drives_pad": exp.get("drives_pad", False)})
        return out

    def cols_of(sig, spec, lit_fn):
        block = cell_block[sig]
        lits = lit_fn(spec)
        return sorted(column_for(block, s, p) for s, p in lits) if lits else None

    # Lower to the physical placement consumed by assemble().
    low = {"inputs": {}, "outputs": {}, "nodes": {}}
    # Device options are design-wide; lowering neither reads nor changes them.
    low["options"] = placement.get("options", {})
    # {enable signal: (GOEn, source)} -- a device-global net, like the options.
    low["goe"] = placement.get("goe", {})
    for sig, spec in outputs.items():
        block = cell_block[sig]
        oe_cols = None
        if spec.get("oe"):
            oe_cols = sorted(column_for(block, s, p) for s, p in spec["oe"])
        low["outputs"][sig] = {"mc": spec["mc"], "pterms": lower_pterms(sig, spec),
                               "expanders": lower_expanders(sig, spec),
                               "invert": spec.get("invert", False),
                               "registered": spec.get("registered"),
                               "toggle": spec.get("toggle", False),
                               "oe_cols": oe_cols,
                               # GOE-borne enable: the net's name, or None. Not a
                               # product term and not a UIM column -- the pad's
                               # `oe_mux` names the net.
                               "oe_goe": spec.get("oe_goe"),
                               # `.pins` attributes are pad properties, so only a
                               # DRIVEN output carries them down to `assemble`;
                               # buried nodes have no pin row to declare one.
                               "attrs": spec.get("attrs", []),
                               "aset_cols": cols_of(sig, spec, _aset_lit),
                               "ptclk_cols": cols_of(sig, spec, _ptclk_lit),
                               "ce_cols": cols_of(sig, spec, _ce_lit),
                               # general 2-input XOR: PT2 as the XOR's operand
                               "xor_pt_cols": cols_of(sig, spec,
                                                      lambda sp: sp.get("xor_pt"))}
    for sig, spec in nodes.items():
        low["nodes"][sig] = {"mc": spec["mc"], "pterms": lower_pterms(sig, spec),
                             "expanders": lower_expanders(sig, spec),
                             "invert": spec.get("invert", False),
                             "toggle": spec.get("toggle", False),
                             "registered": spec.get("registered"),
                             "aset_cols": cols_of(sig, spec, _aset_lit),
                             "ptclk_cols": cols_of(sig, spec, _ptclk_lit),
                             "ce_cols": cols_of(sig, spec, _ce_lit),
                             "xor_pt_cols": cols_of(sig, spec,
                                                    lambda sp: sp.get("xor_pt"))}
    # Foldback publishers: the wide AND on PT1, its literals routed as ordinary
    # UIM sources of the publisher's block (readers reference it by the FLB column,
    # handled in column_for above).
    low["foldbacks"] = [
        {"mc": spec["mc"],
         "pt1_cols": sorted(column_for(fb_block[name], s, p) for s, p in spec["pterm"])}
        for name, spec in foldbacks.items()]
    # Physical routing: set every routed UIM switch to its source.
    #  * a pad (`M<n>_PAD`): a plain input also gets the input-pad macrocell
    #    config; a feedback pad (an output read back through its own pad) only
    #    gets the UIM route (its macrocell is the driving output);
    #  * a macrocell feedback (`MC<n>_FB`, a buried node read back into the
    #    array): only the UIM route — its macrocell is the driving node.
    # Every DECLARED input pad, whether or not any product term reads it. A pad
    # used only as a global clock/clear takes no UIM switch, so it would not
    # appear in `low["inputs"]` below — and the driver-off guard in `assemble`
    # needs to see it anyway (see the comment at that guard).
    low["input_pads"] = {src[:-4] for sig, src in placement.get("inputs", {}).items()
                         if isinstance(src, str) and src.endswith("_PAD")}
    low["mc_fb_switches"] = {}
    for (block, src), sw in routes.items():
        if src.endswith("_PAD"):
            low["inputs"][sw] = {"pad": src[:-4], "uim": sw,
                                 "feedback": src in feedback_src}
        else:
            low["mc_fb_switches"][sw] = src

    return assemble(dev, low, template_fuses)


# Declarative placement for the hand-placed inverter: a (pad M5) -> UIM44 -> MC11.PT1
# col 59 -> XOR-invert -> y (pad M11 = MC11). Pins: a=2, y=44.
INVERT_PLACEMENT = {
    "inputs": {"a": {"pad": "M5", "uim": "UIM44"}},
    "outputs": {"y": {"mc": "MC11", "pterms": [{"pt": "PT1", "cols": [59]}]}},
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="assemble the hand-placed inverter bitstream")
    ap.add_argument("-o", "--out", type=Path,
                    default=HERE / "designs" / "invert" / "build" / "invert.jed")
    ap.add_argument("--device", default="ATF1504AS")
    ap.add_argument("--package", default="TQFP44")
    args = ap.parse_args(argv)

    dev = Device(args.device, package=args.package)
    fuses = assemble(dev, INVERT_PLACEMENT)
    text = jesd.write_jed(fuses, design_spec=f"atf-fit invert  ({args.device})",
                          device=args.device)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(text.encode("latin-1"))
    print(f"wrote {args.out}  (QF{len(fuses)}, *C={jesd.fuse_checksum(fuses):04X})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
