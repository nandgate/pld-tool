#!/usr/bin/env python3
# suite: host
# (test/suite.py runs this gate on the host: it drives the container itself.)
"""Gate: ``pack()``'s covers must behave like the netlist they were built from.

`test_words_equiv` proves the *front end* faithful (word netlist == `$sop`
netlist) and the RTL walks prove *assembly* faithful for small designs; this
checks the packer -- flattening, cut selection, polarity choice, foldback
extraction, toggle re-encoding, resubstitution -- end to end. A design can fit,
assemble and pass every other gate while being functionally WRONG (a clock
divider that never loads), if the packer's OUTPUT is never compared with its
INPUT.

HOW. Co-simulate the two representations at the PORT level on the same random
stimulus:

  GOLD  the `$sop` netlist `pack()` consumed, lowered by yosys and run under
        iverilog with yosys's own cell models -- tools that are not mine.
  GATE  `pack()`'s covers, evaluated directly by the small reference simulator
        below, which shares nothing with `assemble`/`verify`/`solver`.

Port-level co-simulation rather than a SAT miter because the two sides identify
signals differently (the netlist by net bits, `pack` by name), and lining those
up is more machinery than the check is worth. Random multi-cycle stimulus is
weaker than a proof -- it is a bug FINDER, not a correctness certificate -- but
it catches this entire class immediately.

Needs the running yosys-dev container (yosys + iverilog), and FAILS without it:
a gate that could not check anything has not passed (test_needs_container.py).

DEPTH AND SEEDS. Defaults are 400 cycles x 10 seeds, and that is not arbitrary:
60 x 3 cannot reach failures that appear at cycle 340 on seed 3, or at seed 4.
Both are overridable for a quick pass, and shortening them is how a blind spot
gets in:

    python3 test/test_pack_equiv.py            # every design with a .words.json
    python3 test/test_pack_equiv.py spichip    # just one
    ATF_FIT_EQUIV_CYCLES=60 ATF_FIT_EQUIV_SEEDS=3 python3 test/test_pack_equiv.py
"""

import hashlib
import json
import multiprocessing
import os
import random
import re
import subprocess
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
REPO = ROOT.parent.parent

from pack import pack, parse_pins                          # noqa: E402
sys.path.insert(0, str(HERE))
import repo_projects                                       # noqa: E402

# Depth and seed count. Defaults are DEEP on purpose -- see the module docstring.
# Overridable for a quick pass.
RST_LOW, RST_RELEASE = 1, 3      # RSTn low over cycles 1..2, rises at cycle 3
CYCLES = int(os.environ.get("ATF_FIT_EQUIV_CYCLES", "400"))
SEEDS = tuple(range(1, int(os.environ.get("ATF_FIT_EQUIV_SEEDS", "10")) + 1))

# The generated testbench declares every SCALAR input `reg <sig> = 1'b1;` (buses
# start at 0). That value is live from time 0 until the first cycle assigns over
# it -- a window with no reset in it, and the only thing that decides what a
# TRANSPARENT LATCH powers up holding, since this fabric gives a latch no reset
# path at all. `ref_sim` seeds a latch's gate from this, so the two sides cannot
# drift apart the way they would if each spelled the initial value itself.
TB_SCALAR_INPUT_INIT = 1


def have_container():
    try:
        r = subprocess.run(["docker", "exec", "yosys-dev", "true"],
                           capture_output=True)
    except OSError:                     # no docker at all (inside the container)
        return False
    return r.returncode == 0


def sh(script):
    return subprocess.run(["docker", "exec", "yosys-dev", "bash", "-lc", script],
                          capture_output=True, text=True)


def to_container(text, work, name):
    """Put `text` in the container as `/tmp/<name>`; returns None, or an error.

    It travels as a file on the /share mount, and the container can see such a
    file stale or cut short just after the host writes it. So the host file gets
    a name never used before, and the container's copy must match its checksum
    before anything reads it: a few tries, then an error that says so."""
    src = work / f"{uuid.uuid4().hex}_{name}"
    src.write_text(text)
    want = hashlib.sha256(src.read_bytes()).hexdigest()
    try:
        r = sh(f"for i in $(seq 20); do cp /share/{src.resolve().relative_to(REPO)} "
               f"/tmp/{name} && echo '{want}  /tmp/{name}' | sha256sum -c --status "
               f"&& exit 0; sleep 0.25; done; exit 1")
    finally:
        src.unlink()
    if r.returncode:
        return (f"the container's copy of {name} never matched the host's: "
                f"{r.stderr.strip()[:200]}")
    return None


# -- GATE side: evaluate pack()'s covers -------------------------------------

def _reset_sig(design, clr_sigs=()):
    """The design's reset input: `async_reset` records polarity but not the net.

    A fallback to the literal string ``"RSTn"`` is a NAME, not a role — on a
    design whose clear pin is spelled differently (`designs/ptce`'s is `rstn`) the
    lookup would miss, `val.get(sig, 1)` return the default 1, and the reference
    simulate the reset as **never asserted**: a phantom failure on correct output,
    or silence about a real reset defect. The role comes from the `.pins` file,
    which is the single source of truth, so take it from there and keep the name
    only as a last resort.
    """
    for s in list(design["outputs"].values()) + list(design.get("nodes", {}).values()):
        r = s.get("registered") or {}
        for key in ("async_set", "async_reset"):
            if (r.get(key) or {}).get("sig"):
                return r[key]["sig"]
    return clr_sigs[0] if clr_sigs else "RSTn"


def ref_sim(design, stim, cycles, clr_sigs=()):
    """Clock ``pack()``'s covers and return each cycle's output values.

    Deliberately independent of assemble/verify/solver: it reads the packed
    design only. A registered cell's D is its cover (inverted when ``invert``);
    a toggle cell's is ``sum ^ Q``; a product-term-clocked cell captures only on
    a rising edge of its clock signal; a cell with a **clock enable** captures
    only while its PT4 enable term is true, and otherwise holds Q.

    A transparent LATCH gated by a product term is level-sensitive here, not
    edge-triggered, and it captures through the window where the data has already
    moved and the gate has not yet (see the comment at the branch). A latch on a
    GLOBAL clock net needs no special case: the gold netlist is sampled just
    after the rising edge, when such a latch is transparent, so "captures every
    cycle" is already its exact behaviour at the sampling instant.
    """
    outs = design["outputs"]
    nodes = design.get("nodes", {})
    fbs = design.get("foldbacks", {})
    cells = {**outs, **nodes}
    regs = {n: s for n, s in cells.items() if s.get("registered")}
    # A tri-state pad's enable is either one AND term on its own PT5 (`oe`) or
    # a buried node carried to it on a global OE net (`oe_goe`).
    combs = {n: s for n, s in cells.items() if not s.get("registered")
             and not s.get("oe") and not s.get("oe_goe")}
    pads = {n: s for n, s in cells.items() if s.get("oe") or s.get("oe_goe")}

    def ce_holds(val, spec):
        """Is this cell's clock enable DEasserted (so the register holds)?

        `pack._apply_clock_enables` moves a register's enable onto PT4 and takes
        it back out of the cover, so a reference that ignores `ce` sees the cover
        capture unconditionally and reports a phantom mismatch on the first held
        cycle. Cells with no enable are unaffected.
        """
        ce = (spec.get("registered") or {}).get("ce")
        if not ce:
            return False
        for sig, pol in ce["term"]:
            v = val.get(sig, 0)
            if (v == 0) if pol == "P" else (v == 1):
                return True                   # a literal is false: enable is off
        return False

    def cover_value(val, spec):
        total = 0
        for term in spec["cover"]:
            v = 1
            for sig, pol in term:
                b = val.get(sig, 0)
                v &= (b ^ 1) if pol == "N" else b
            total |= v
        return total

    state = {n: 0 for n in regs}
    # Seed each product-term clock from the FIRST cycle's inputs. Defaulting to 0
    # makes a clock that starts HIGH (an idle-high strobe like WRn) look like a
    # rising edge on cycle 0, firing every PT-clocked register spuriously -- which
    # showed up as this reference disagreeing with the netlist about when a
    # transaction starts, and was mistaken for a packer bug.
    prev_clk = {}
    for n, sp in regs.items():
        r = sp["registered"]
        if "ptclk" in r:
            c0 = stim[0].get(r["ptclk"]["sig"], 0)
            prev_clk[n] = (c0 ^ 1) if r["ptclk"].get("active_low") else c0
        if r.get("latch"):
            # A LATCH has no reset on this fabric, so what it powers up holding
            # is decided entirely by the window before cycle 0's stimulus lands:
            # the testbench's inputs are live at `TB_SCALAR_INPUT_INIT` while the
            # first cycle's DATA is applied, and the gates move `#2` later. So a
            # latch whose gate starts high is transparent through that window and
            # comes out holding cycle 0's data -- not the 0 that `state` starts
            # every other cell at.
            prev_clk[n] = TB_SCALAR_INPUT_INIT
    def settle(val, cyc, regvals):
        """Drive the combinational cells, foldback columns and pads to a fixpoint.

        Called BEFORE the clock edge and AGAIN after the product-term-clocked
        registers update: a PT clock's edge falls BETWEEN global-clock edges, so
        what it captures propagates COMBINATIONALLY before the global edge samples
        it. See the two-phase update below.
        """
        for _ in range(16):                       # settle combinational logic
            changed = False
            for n, s in fbs.items():              # column = COMPLEMENT of the cube
                v = 1
                for sig, pol in s["term"]:
                    b = val.get(sig, 0)
                    v &= (b ^ 1) if pol == "N" else b
                if val.get(n) != v ^ 1:
                    val[n] = v ^ 1
                    changed = True
            for n, s in combs.items():
                out = cover_value(val, s)
                if s.get("invert"):
                    out ^= 1
                if val.get(n) != out:
                    val[n] = out
                    changed = True
            # BIDIRECTIONAL PADS. The array reads what is ON the pin, not what
            # the macrocell would drive: the chip's own driver while its
            # output-enable is asserted, and the OUTSIDE WORLD otherwise. Taking a
            # pad's cover unconditionally would model it as if OE were always on,
            # and a design whose host WRITES to the bus would be mis-simulated on
            # every write cycle (it would read its own read-path drive instead of
            # the byte the host put there).
            for n, s in pads.items():
                if n in regs:
                    driven = regvals[n]
                else:
                    driven = cover_value(val, s)
                    if s.get("invert"):
                        driven ^= 1
                if s.get("oe_goe"):
                    on = val.get(s["oe_goe"], 0)  # the enable node's value
                else:
                    on = 1
                    for sig, pol in s["oe"]:
                        b = val.get(sig, 0)
                        on &= (b ^ 1) if pol == "N" else b
                pad = driven if on else stim[cyc].get(n, 0)
                if val.get(n) != pad:
                    val[n] = pad
                    changed = True
            if not changed:
                break

    trace = []
    for cyc in range(cycles):
        val = dict(stim[cyc])
        val.update(state)
        settle(val, cyc, state)
        # TWO-PHASE UPDATE. A product-term-clocked register belongs to another
        # clock domain, and its edge falls BETWEEN global-clock edges -- so the
        # clock domain sees its new value in the SAME cycle. Updating everything
        # simultaneously from the old state made every CDC synchronizer read one
        # cycle late, and the gate then blamed the async register (wr_start_tgl)
        # instead of the real fault downstream.
        nxt = {}
        for n, s in regs.items():
            if "ptclk" not in s["registered"]:
                continue
            raw = cover_value(val, s)
            nv = raw ^ state[n] if s.get("toggle") else \
                (raw ^ 1 if s.get("invert") else raw)
            c = val.get(s["registered"]["ptclk"]["sig"], 0)
            if s["registered"]["ptclk"].get("active_low"):
                c ^= 1
            if s["registered"].get("latch"):
                # A LATCH is level-sensitive: transparent while the gate is high,
                # holding when it is low. Reading it as an edge instead would
                # capture only on the 0->1 transition and hold through the whole
                # transparent window -- which agrees with the netlist on the
                # cycle the gate rises and disagrees on every one after it.
                #
                # The gate is `c OR its previous level`, and that is not a
                # subtlety about latches -- it is `netlist_trace`'s stimulus
                # ORDER, which this reference has to match. Each cycle sets the
                # data first and moves the product-term signals `#2` later (a
                # deliberate setup time, so a PT clock never races the data it
                # samples). A latch whose gate was OPEN therefore sees the new D
                # through that window and carries it away when the gate shuts.
                # Modelling only the new gate level made the reference hold the
                # PREVIOUS value on exactly those cycles.
                if not (c or prev_clk.get(n, c)):
                    nv = state[n]
            elif not (prev_clk.get(n, 0) == 0 and c == 1) or ce_holds(val, s):
                nv = state[n]
            prev_clk[n] = c
            nxt[n] = nv
        val.update(nxt)                       # the clock domain sees them now
        # ...and so does everything COMBINATIONAL between them and the global
        # registers. Updating `val` alone left every foldback column and buried
        # comb cell holding values computed from the PRE-edge state, so a global
        # register whose D reaches a reset-clocked register THROUGH logic sampled
        # the stale one (on `cnt5`, at the reset release, the netlist loads the
        # counter with the newly strapped period and such a reference would load
        # the previous one -- a one-cycle lag that looks like a packer defect).
        # iverilog propagates the whole cone; so must this.
        settle(val, cyc, {**state, **nxt})
        for n, s in regs.items():
            if "ptclk" in s["registered"]:
                continue
            raw = cover_value(val, s)
            nv = raw ^ state[n] if s.get("toggle") else \
                (raw ^ 1 if s.get("invert") else raw)
            if ce_holds(val, s):
                nv = state[n]                 # clock enable off: hold Q
            nxt[n] = nv
        # Asynchronous reset AND set. A cell with `async_set` resets to 1, not 0
        # -- `tests/spichip`'s O[] port does exactly that -- so modelling only the reset
        # makes the reference disagree with the netlist during reset and reports a
        # phantom failure. The reset signal is named in the spec; `async_reset`
        # carries only a polarity, so fall back to the design's reset input.
        for n, s in regs.items():
            r = s["registered"]
            for key, level in (("async_reset", 0), ("async_set", 1)):
                a = r.get(key)
                if not a:
                    continue
                sig = a.get("sig") or _reset_sig(design, clr_sigs)
                v = val.get(sig, 1)
                if (v == 0) if a.get("active_low", True) else (v == 1):
                    nxt[n] = level
        state = nxt
        # Sample AFTER the edge, exactly as the netlist testbench does: settle the
        # combinational cells against the NEW state, then read every output --
        # registered from state, combinational from the settled values. (Recording
        # only registered outputs made every combinational one read 0, which looked
        # like a packer bug and was mine.)
        #
        # This used to be a hand-rolled copy of `settle` that ran the foldback
        # columns and the comb cells but NOT the pads, so a bidirectional pad would
        # keep the raw external stimulus here instead of the value the chip
        # drives, and anything COMBINATIONAL reading that pad would sample the
        # stimulus (`tests/dk3io`: LED1 = IOP reading 1 while the pad is driven 0).
        # Call `settle` itself; do not re-derive it.
        val = dict(stim[cyc])
        val.update(state)
        settle(val, cyc, state)
        row = {n: (state[n] if n in regs else val.get(n, 0))
               for n in list(outs) + list(nodes)}
        # What is ON each tri-state pin: the chip's drive while its enable is
        # on, the outside world's otherwise. Kept apart from the cell's own
        # value, which for a registered pad is its Q whatever the enable says.
        row.update({f"pad:{n}": val.get(n, 0) for n in pads})
        trace.append(row)
    return trace


_TAG = {}


def _tag():
    """Per-process unique token for the container's temp files.

    PID ALONE IS NOT ENOUGH. PIDs are **recycled**: a fresh run can inherit the
    id of a worker whose container-side yosys/iverilog is still draining, and then
    both write the same `/tmp/<top>_gold_<id>.v` -- a `Malformed statement` on a
    gold netlist that is well formed when inspected. A FALSE FAILURE rather than a
    false pass, but a flaky gate is a gate people learn to ignore. The random half
    removes the whole class.
    """
    pid = os.getpid()
    if _TAG.get("pid") != pid:                 # a forked worker re-tags itself
        _TAG.clear()
        _TAG.update(pid=pid, tag=f"{pid}_{uuid.uuid4().hex[:8]}")
    return _TAG["tag"]


# -- GOLD side: simulate the netlist with yosys + iverilog --------------------

def _bus(sigs):
    """Group ``name[i]`` signals into buses: {base: [bit indices] or None}."""
    out = {}
    for s in sigs:
        m = re.match(r"^(.*)\[(\d+)\]$", s)
        if m:
            out.setdefault(m.group(1), []).append(int(m.group(2)))
        else:
            out[s] = None
    return out


def gold_registers(gold_v_text, design):
    """Internal registers the netlist still names AND ``pack`` also has cells for.

    Comparing only PORTS says a design is broken; comparing REGISTERS says which
    one broke first, which is the difference between "the design is wrong" and
    "div_cnt[0] never loads". yosys keeps public names through techmap, so
    ``reg [4:0] div_cnt;`` survives and can be sampled hierarchically.
    """
    cells = set(design.get("nodes", {}))
    found = {}
    for m in re.finditer(r"^\s*reg\s*(?:\[(\d+):(\d+)\]\s*)?\\?([A-Za-z_][\w$]*)\s*;",
                         gold_v_text, re.M):
        hi, _lo, name = m.group(1), m.group(2), m.group(3)
        width = int(hi) + 1 if hi else 1
        bits = [f"{name}[{i}]" for i in range(width)] if width > 1 else [name]
        if all(b in cells for b in bits):
            found[name] = bits
    return found


def netlist_trace(words_json, in_sigs, out_sigs, stim, cycles, work, clocks,
                  internals=None, ptclk_sigs=(), io_sigs=()):
    """Lower the ``$sop`` netlist to gates and sample its outputs each cycle.

    ``io_sigs`` are **bidirectional pads**. They are not stimulus in the ordinary
    sense and not outputs either: the array reads whatever is ON the pin, which is
    the chip's own driver while its output-enable is asserted and **the outside
    world otherwise**. Modelling only the first half cannot check `tests/spichip`
    at all — its entire write path is `tx_data_latch <= D` on a host write, and
    with nothing driving `D` the netlist would capture 0 forever while the
    reference captured the chip's own read-path drive.

    So the pad gets a **weak** external driver here and a strong one from the DUT:
    `assign (weak0, weak1) D = D$ext;`. Verilog strength resolution then gives
    exactly `OE ? chip_drive : external_stim` — the DUT wins whenever it drives,
    the stimulus shows through whenever it does not. This also means `tribuf
    -logic` must NOT run for such a design: it replaces the tri-state with plain
    logic and there is no longer a pin for the world to drive.
    """
    top = next(n for n, m in json.load(open(words_json))["modules"].items()
               if "blackbox" not in m.get("attributes", {}))
    rel = Path(words_json).resolve().relative_to(REPO)
    # Container temp files are per-PROCESS: with fixed names, two concurrent runs
    # of this gate (an A/B of two configurations, say) would overwrite each
    # other's gold netlist and vvp binary inside the shared container, producing
    # results that belong to neither run.
    v = f"/tmp/{top}_gold_{_tag()}.v"
    # `tribuf -logic` collapses tri-state into ordinary logic, which destroys the
    # very pin an `io` pad needs. Keep the `$_TBUF_` cells when there are io pads
    # to drive (iverilog models them from yosys's own simcells.v); designs with no
    # io pad take the original path unchanged.
    tribuf = "" if io_sigs else "tribuf -logic; "
    r = sh(f"yosys -qp 'read_json /share/{rel}; {tribuf}techmap; opt; "
           f"write_verilog -noattr {v}'")
    if r.returncode:
        return None, f"yosys: {r.stderr.strip()[:200]}"

    ins, outs, ios = _bus(in_sigs), _bus(out_sigs), _bus(io_sigs)
    decls, conns = [], []
    for base, bits in ios.items():
        w = "" if bits is None else f"[{max(bits)}:0] "
        decls.append(f"    wire {w}{base};")
        decls.append(f"    reg  {w}{base}$ext = 0;")
        # weak: the DUT's driver wins while its OE is on, the stimulus shows
        # through while it is off. That IS `OE ? chip_drive : external_stim`.
        decls.append(f"    assign (weak0, weak1) {base} = {base}$ext;")
        conns.append(f".{base}({base})")
    for base, bits in ins.items():
        if bits is None:
            decls.append(f"    reg {base} = 1'b{TB_SCALAR_INPUT_INIT};")
        else:
            decls.append(f"    reg [{max(bits)}:0] {base} = 0;")
        conns.append(f".{base}({base})")
    for base, bits in outs.items():
        decls.append(f"    wire {'' if bits is None else f'[{max(bits)}:0] '}{base};")
        conns.append(f".{base}({base})")
    for c in clocks:
        decls.append(f"    reg {c} = 1'b0;")
        conns.append(f".{c}({c})")

    watch = (list(out_sigs) + list(io_sigs)
             + [f"u.{n}" for n in (internals or {})])
    fmt = " ".join(["%b"] * len(watch))
    args = ", ".join(watch)
    # A product-term clock is another domain's CLOCK. Changing it in the same
    # instant as the data it samples is a RACE -- the `posedge WRn` block and the
    # `CEn/CSn/A0` it reads update at one simulation time, and which wins is
    # simulator-dependent. Hardware requires setup time, so give it some: data
    # first, then the async clocks 2ns later.
    body = []
    data_sigs = [s for s in in_sigs if s not in ptclk_sigs]
    for cyc in range(cycles):
        sets = " ".join(f"{s} = 1'b{stim[cyc][s]};" for s in data_sigs)
        # what the world puts on each bidirectional pad this cycle
        sets += "".join(f" {s}$ext = 1'b{stim[cyc][s]};"
                        if bits is None else ""
                        for s, bits in ios.items())
        for base, bits in ios.items():
            if bits is None:
                continue
            for b in bits:
                sets += f" {base}$ext[{b}] = 1'b{stim[cyc][f'{base}[{b}]']};"
        body.append(f"        {sets}")
        # STAGGER the async strobes -- one #2 step EACH, never together. Moving
        # them in a single instant is a race whenever one of them also gates a
        # bus: `tests/spichip`'s `RDn` is both a product-term clock and
        # the D-bus output-enable, so `RDn` releasing the bus in the same instant
        # `WRn` captures it leaves the two sides latching different bytes (gold gets
        # the read data still on the pins, the reference the host's byte,
        # both from the SAME pin value). Real hardware never asserts two strobes
        # simultaneously either; giving each its own settling step makes the
        # handover deterministic instead of simulator-order dependent.
        for s in ptclk_sigs:
            body.append(f"        #2 {s} = 1'b{stim[cyc][s]};")
        if clocks:
            body.append(f"        @(posedge {clocks[0]}); #1; "
                        f"$display(\"{fmt}\", {args});")
        else:
            # A purely combinational design has no clock to synchronise to.
            # Settle, then sample. (Without this the generator indexed
            # clocks[0] unconditionally and died on the first design that
            # had no register at all.)
            body.append(f"        #10; $display(\"{fmt}\", {args});")

    tb = ("`timescale 1ns/1ps\nmodule tb;\n"
          + "\n".join(decls) + "\n"
          + f"    {top} u({', '.join(conns)});\n"
          + "".join(f"    always #5 {c} = ~{c};\n" for c in clocks)
          + "    initial begin\n"
          + "\n".join(body) + "\n"
          + "        $finish;\n    end\nendmodule\n")
    tbn = f"tb_pack_equiv_{_tag()}.v"
    err = to_container(tb, work, tbn)
    if err:
        return None, err
    vvp = f"/tmp/pe_{_tag()}.vvp"
    r = sh(f"iverilog -g2012 -o {vvp} /tmp/{tbn} {v} "
           f"/usr/share/yosys/simcells.v && vvp {vvp}")
    if r.returncode:
        return None, f"iverilog/vvp: {(r.stderr or r.stdout).strip()[:300]}"
    rows = [ln.strip() for ln in r.stdout.splitlines()
            if ln.strip() and set(ln.strip()) <= set("01xz ")
            and len(ln.split()) == len(watch)]
    if len(rows) < cycles:
        return None, f"only {len(rows)} of {cycles} sample rows"
    return rows, None


def build_stim(rng, sigs, resets, cycles):
    """Random per-cycle input values, with the reset edges in a QUIESCENT window.

    RSTn is high, then takes a real FALLING edge, then is released. Starting it
    low fires no `negedge`, leaves every async-reset flop at X and the design does
    nothing -- the classic TB trap.

    Every input is held FROZEN across the reset pulse and a cycle either side of
    each edge: nothing but RSTn moves while the design is being reset or
    released. That is what hardware presents, and it costs 5 cycles of 400. (A
    design that CLOCKS A REGISTER FROM THE RESET PIN -- `cnt5`'s `strap`,
    `tests/spichip`'s `div_strap` -- would otherwise have that register's DATA and
    its CLOCK moving in the same instant. The reference's post-PT-clock re-settle
    in `ref_sim` is what makes such a design agree; `ATF_FIT_EQUIV_NOHOLD=1`
    removes the window for comparison.)
    """
    lo, hi = RST_LOW, RST_RELEASE                 # low over [lo, hi), rises at hi
    hold = range(max(lo - 1, 0), min(hi + 2, cycles))
    if os.environ.get("ATF_FIT_EQUIV_NOHOLD"):    # A/B knob, see above
        hold = ()
    stim, held = [], None
    for c in range(cycles):
        row = {s: rng.randint(0, 1) for s in sigs if s not in resets}
        if c in hold:
            held = held if held is not None else row
            row = dict(held)
        else:
            held = None
        row.update({s: (0 if lo <= c < hi else 1) for s in resets})
        stim.append(row)
    return stim


def fit_env(wj):
    """The ``FIT_ENV`` of the project a ``build/<top>.words.json`` belongs to, as
    a dict: the settings `make atf-fit` packs it with. Empty for a fixture.

    Without this the gate would pack `tests/spichip` with NO settings -- a packing
    that never ships -- and its pass would say nothing about the one `make`
    builds."""
    mk = wj.parent.parent / "Makefile"
    if wj.parent.name != "build" or not mk.exists():
        return {}
    text = mk.read_text().replace("\\\n", " ")       # make's line continuation
    for line in text.splitlines():
        m = re.match(r"\s*FIT_ENV\s*:?=\s*(.*)", line)
        if m:
            return dict(kv.split("=", 1) for kv in m.group(1).split())
    return {}


def check_design_with_env(wj, env):
    """Run ONE design in a child process with its project's FIT_ENV applied:
    `pack` reads its settings when it is imported, so they cannot be changed in
    this process."""
    stem = wj.name.replace(".words.json", "")
    r = subprocess.run([sys.executable, __file__, str(wj)],
                       env={**os.environ, **env, "ATF_FIT_EQUIV_JOBS": "1"},
                       capture_output=True, text=True)
    lines = [l for l in r.stdout.splitlines()
             if l.strip() and not l.startswith(("pack-vs-netlist", "PASS", "FAIL"))]
    note = "      with FIT_ENV " + " ".join(f"{k}={v}" for k, v in sorted(env.items()))
    if r.returncode != 0 and not lines:
        lines = [f"  XX  {stem:16s} child run failed: {r.stderr.strip()[-300:]}"]
    return stem, r.returncode == 0, lines + [note]


def check_design(wj):
    """Co-simulate ONE design; returns (stem, ok, lines) with ok True/False/None.

    Split out of `main` so `-j` can run designs in separate PROCESSES. Everything
    a worker touches is already per-process: the container's gold netlist and vvp
    binary are named with `os.getpid()` (they were fixed names once, and two
    concurrent runs silently overwrote each other's files inside the shared
    container -- see `netlist_trace`), and so is the generated testbench. Output
    is returned rather than printed so one design's lines cannot interleave with
    another's.
    """
    env = fit_env(wj)
    if any(os.environ.get(k) != v for k, v in env.items()):
        return check_design_with_env(wj, env)
    out = []
    work = ROOT / "build"
    work.mkdir(exist_ok=True)
    stem = wj.name.replace(".words.json", "")
    pins = next((p for p in [wj.parent / f"{stem}.pins",
                             wj.parent.parent / f"{stem}.pins"]
                 if p.exists()), None)
    if pins is None:
        # Not a skip: a design this gate cannot pack is a design it has not
        # checked, and a skip used to count as a pass.
        out.append(f"  FAIL {stem:15s} no {stem}.pins beside it or its build/ -- "
                   f"cannot pack it")
        return stem, False, out
    try:
        design = pack(str(wj), str(pins))
    except Exception as e:
        # A DESIGN THAT WILL NOT PACK IS A FAILURE, not a skip.
        #
        # A pack failure is a FAILURE, not "nothing to compare": otherwise any
        # change that broke packing for a design in the tree would be invisible
        # to the repo's strongest gate. Every design in the tree packs. If a
        # refusal fixture is ever added here deliberately, it needs its own gate,
        # not silence in this one.
        out.append(f"  XX  {stem:16s} pack failed: {str(e)[:60]}")
        return stem, False, out
    # Roles come from the .pins file, the single source of truth. `clk` is
    # free-running; `clr` is a RESET and must be driven from the stimulus --
    # classifying it as a clock (it is not in design["inputs"], being a global
    # net) generated `always #5 RSTn = ~RSTn`, held the netlist in reset half
    # the time, and made this gate report a phantom failure on a design that
    # is provably correct.
    roles = parse_pins(str(pins))
    clocks = [s for s, r in roles.items() if r["role"] == "clk"]
    resets = [s for s, r in roles.items() if r["role"] == "clr"]
    in_sigs = sorted(set(design["inputs"]) | set(resets))
    ptclk_sigs = sorted({(c.get("registered") or {}).get("ptclk", {}).get("sig")
                         for c in list(design["outputs"].values())
                         + list(design.get("nodes", {}).values())
                         if (c.get("registered") or {}).get("ptclk")} & set(in_sigs))
    out_sigs = sorted(o for o, s in design["outputs"].items()
                      if not s.get("oe") and not s.get("oe_goe"))
    # ...but they are still PINS the world can drive, so they need stimulus.
    # Comparing their driven value is a separate question (the packed side
    # models OE explicitly); what matters here is that the array reads the
    # same thing on both sides. See `netlist_trace`'s io_sigs.
    io_sigs = sorted(o for o, s in design["outputs"].items()
                     if s.get("oe") or s.get("oe_goe"))
    # AND THEY ARE COMPARED: otherwise a design whose outputs are all tri-state
    # (`breakout_test`, `iobus`, `keeper`, `tristate`) gets no checking at all
    # while the gate says PASS. Both sides resolve a pad the same way -- the chip's drive while its enable is
    # on, the outside world's random value otherwise -- so comparing what is ON
    # the pin catches a wrong data cover, and a wrong enable on every cycle
    # where the world and the chip disagree.
    ports = out_sigs + io_sigs
    if not ports:
        out.append(f"  FAIL {stem:15s} no outputs to compare -- nothing was checked")
        return stem, False, out
    ok, internals = True, {}
    for seed in SEEDS:
        rng = random.Random(seed)
        stim = build_stim(rng, list(in_sigs) + io_sigs, resets, CYCLES)
        if seed == SEEDS[0]:
            # one throwaway lowering to discover which registers survived
            netlist_trace(wj, in_sigs, out_sigs, stim, 2, work, clocks,
                          None, ptclk_sigs, io_sigs)
            gv = sh(f"cat /tmp/{Path(wj).name.replace('.words.json','')}"
                    f"_gold_{_tag()}.v")
            internals = gold_registers(gv.stdout, design)
        gold, err = netlist_trace(wj, in_sigs, out_sigs, stim, CYCLES,
                                  work, clocks, internals, ptclk_sigs,
                                  io_sigs)
        if gold is None:
            # A gate that cannot run must not report success -- that is the
            # exact false-green this file exists to prevent.
            out.append(f"  XX  {stem:16s} gold sim FAILED to run: {err}")
            ok = False
            break
        gate = ref_sim(design, stim, CYCLES, tuple(resets))
        for c, row in enumerate(gold[:len(gate)]):
            fields = row.split()
            # Compare per FIELD, not per ROW. `if "x" in row or "z" in row:
            # continue` would throw the WHOLE cycle away when any single watched
            # signal is undefined or floating -- and on `tests/spichip` that is
            # almost always true, because a tri-state pad reads `z` whenever the
            # design is not driving it (56 of 60 cycles discarded, leaving 4
            # actually compared). An `x`/`z` on ONE signal says
            # nothing about the others: internal registers and the remaining
            # ports are perfectly comparable on that cycle, so skip only the
            # undefined FIELDS.
            want_ports, got_ports = [], []
            for i, s_ in enumerate(ports):
                f = fields[i]
                if "x" in f or "z" in f:
                    continue
                want_ports.append(f)
                got_ports.append(str(gate[c].get(
                    f"pad:{s_}" if s_ in io_sigs else s_, 0)))
            # Internal registers are checked FIRST: a port mismatch tells you
            # the design is wrong, a register mismatch tells you WHICH cell.
            culprit = None
            for i, (nm, bits) in enumerate(internals.items()):
                f = fields[len(ports) + i]
                if "x" in f or "z" in f:
                    continue                  # this register only, not the cycle
                want = int(f, 2)
                got = sum(gate[c].get(b, 0) << k for k, b in enumerate(bits))
                if want != got:
                    culprit = (nm, want, got)
                    break
            if culprit or want_ports != got_ports:
                if culprit:
                    nm, want, got = culprit
                    out.append(f"  XX  {stem:16s} seed {seed} cycle {c}: first "
                          f"divergent REGISTER {nm} netlist={want} packed={got}")
                else:
                    out.append(f"  XX  {stem:16s} seed {seed} cycle {c}: ports "
                          f"netlist={want_ports} packed={got_ports} "
                          f"({','.join(ports)})")
                ok = False
                break
        if ok is False:
            break
    if ok is True:
        out.append(f"  OK  {stem:16s} {len(out_sigs)} output(s) + "
                   f"{len(io_sigs)} tri-state pad(s) match over "
                   f"{CYCLES} cycles x {len(SEEDS)} seeds")
    return stem, ok, out


def main():
    if not have_container():
        print("FAIL: the yosys-dev container is not running, so nothing was "
              "checked.\n      Start it (./docker/yosys.sh start) and run this "
              "on the host.")
        return 1
    # `-j N` runs N designs at once (0 = one per core). The gate is otherwise
    # single-threaded: `pack()` in Python, then one yosys+iverilog round trip per
    # seed, one design at a time -- one core on a 16-core machine, and the reason
    # the 400x10 defaults look expensive. Designs are independent, so this is the
    # whole of the parallelism. NOTE it does NOT split the seeds of a single
    # design, so `-j` buys nothing when you name just one.
    argv, only, jobs = sys.argv[1:], [], int(os.environ.get("ATF_FIT_EQUIV_JOBS", "1"))
    while argv:
        a = argv.pop(0)
        if a == "-j":
            jobs = int(argv.pop(0))
        elif a.startswith("-j"):
            jobs = int(a[2:])
        else:
            only.append(a)
    if jobs <= 0:
        jobs = os.cpu_count() or 1
    # Every project wherever it sits, each one required (repo_projects).
    cands = repo_projects.fixtures(".words.json") + \
        repo_projects.outputs(".words.json", REPO)
    cands = [c for c in cands if not only or any(o in str(c) for o in only)]
    if not cands:
        print(f"FAIL: no design matches {' '.join(only)}")
        return 1
    jobs = min(jobs, len(cands))
    print(f"pack-vs-netlist co-simulation over {len(cands)} design(s), "
          f"{CYCLES} cycles x {len(SEEDS)} seeds"
          + (f", {jobs} at a time" if jobs > 1 else ""))
    failed = []
    if jobs > 1:
        # Results stream in as they finish, so a long design does not hold up the
        # report; the FAILED list at the end is sorted, so the verdict is
        # deterministic even though the order of the lines above it is not.
        with multiprocessing.Pool(jobs) as pool:
            for stem, ok, lines in pool.imap_unordered(check_design, cands):
                print("\n".join(lines), flush=True)
                if ok is not True:     # no verdict is not a pass
                    failed.append(stem)
    else:
        for wj in cands:
            stem, ok, lines = check_design(wj)
            print("\n".join(lines), flush=True)
            if ok is not True:
                failed.append(stem)
    print()
    if failed:
        print(f"FAIL: {len(failed)} design(s) where pack()'s covers do not match "
              f"the netlist, or that could not be checked: "
              f"{', '.join(sorted(failed))}")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
