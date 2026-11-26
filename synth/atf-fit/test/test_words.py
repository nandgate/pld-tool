#!/usr/bin/env python3
"""Gate for the word-level front end (``words.py``).

``words.py`` rewrites a Yosys word-level netlist into the ``$sop`` vocabulary the
packer reads. That rewrite must be **exact**, and it is the kind of code that is
easy to check blindly: a checker that re-derives `A - 1` the same ripple-of-XOR
way `words.py` does would agree with its mistakes.

So the checker here does not share an implementation with the thing it checks:

* the **reference** side interprets each word-level cell with plain Python
  integer semantics — `$sub` is `(a - b) & mask`, `$eq` is `a == b`, `$pmux` is
  an index lookup;
* the **subject** side evaluates the emitted `$sop`/`$_NOT_`/`$_TBUF_` netlist
  bit by bit.

Neither knows about the other's decomposition, so the borrow-chain identity, the
mux polarity, the clock-enable fold and the `$pmux` priority order are all really
under test. What is compared, over random assignments to every primary input,
register output and pad, is:

* each register's **effective next state** (gold folds `EN` itself: `EN ? D : Q`),
* each output pad's driven value and its output-enable,

plus a structural check that every register kept its clock, its async-reset net
and its reset polarity, and one that logic reading a combinational OUTPUT reads
that output back rather than a copy of its cone (`zero = (y == 0)` in
`examples/alu` must not be re-derived through the adder). A mutation restoring
the look-through must fail it.

No container. Run: ``python3 test/test_words.py``.
"""

import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import words                                             # noqa: E402
from words import elaborate, translate                   # noqa: E402
sys.path.insert(0, str(HERE))
import repo_projects                                     # noqa: E402

REPO = ROOT.parent.parent
REGISTERS = ("$dff", "$adff", "$dffe", "$adffe")

# Transparent latches are checked separately from registers, and NOT by their
# "effective next state". A register's enable is folded into D (`EN ? D : Q`) and
# both sides can be compared on that folded value; a latch's hold comes from the
# storage element instead, so `words.py` hands D over unfolded and the gate net
# to compare is the RAW D. Comparing a latch the register way would demand the
# fold and pass only if `words.py` built the combinational loop it must not build.
LATCHES = ("$dlatch",)


def word_netlists():
    """Every word-level netlist in the repo: the fitter's own fixtures plus each
    project's ``build/``, wherever the project sits (``repo_projects``: a project
    missing one is an error, not a smaller pass). Both are produced by
    ``synth_word.ys``."""
    return (repo_projects.fixtures(".word.json")
            + repo_projects.outputs(".word.json", REPO))


# -- reference: word-level cells, plain integer semantics ---------------------


def _twos(v, w):
    """Reinterpret a ``w``-bit pattern as a two's-complement integer."""
    return v - (1 << w) if (w and (v >> (w - 1)) & 1) else v


def _param(cell, name, default=0):
    v = cell.get("parameters", {}).get(name)
    if v is None:
        return default
    return int(v, 2) if isinstance(v, str) else int(v)


def _leaves(mod):
    """Bits the simulation treats as free: primary inputs, register outputs, and
    tri-state pads (a pad's level is set by the outside world when nobody drives
    it, so it is an input to the array, not a function of it)."""
    leaves = set()
    for p in mod["ports"].values():
        if p["direction"] in ("input", "inout"):
            leaves |= {b for b in p["bits"] if isinstance(b, int)}
    for c in mod["cells"].values():
        if (c["type"] in REGISTERS or c["type"] in LATCHES
                or c["type"].startswith(("$_DFF", "$_DLATCH"))):
            leaves |= {b for b in c["connections"]["Q"] if isinstance(b, int)}
        if c["type"] in ("$tribuf", "$_TBUF_"):
            leaves |= {b for b in c["connections"]["Y"] if isinstance(b, int)}
    return leaves


class WordSim:
    """Evaluate a word-level module by interpreting each cell as integer math."""

    def __init__(self, mod):
        self.mod = mod
        self.drv = {}
        for name, c in mod["cells"].items():
            for port, d in c.get("port_directions", {}).items():
                if d == "output":
                    for i, b in enumerate(c["connections"][port]):
                        if isinstance(b, int):
                            self.drv[b] = (name, c, port, i)

    def run(self, env):
        self.env = dict(env)
        self.done = set()
        out = {}
        for name, c in self.mod["cells"].items():
            if c["type"] in REGISTERS:
                out[name] = self._next_state(c)
        return out

    def bit(self, b):
        if isinstance(b, str):
            return 1 if b == "1" else 0
        if b in self.env:
            return self.env[b]
        name, cell, port, idx = self.drv[b]
        if name not in self.done:
            self.done.add(name)
            self._eval(name, cell)
        return self.env[b]

    def val(self, cell, port, width=None, signed=False):
        bits = [self.bit(b) for b in cell["connections"][port]]
        if width is not None:
            fill = bits[-1] if (signed and bits) else 0
            bits = bits[:width] + [fill] * max(0, width - len(bits))
        return sum(v << i for i, v in enumerate(bits))

    def put(self, cell, port, value):
        for i, b in enumerate(cell["connections"][port]):
            if isinstance(b, int):
                self.env[b] = (value >> i) & 1

    def _next_state(self, cell):
        """Effective next value of a register, with its clock enable folded in —
        the same thing ``words.py`` folds into D, computed a different way."""
        w = _param(cell, "WIDTH", 1)
        q = self.val(cell, "Q")
        d = self.val(cell, "D")
        if cell["type"] in ("$dffe", "$adffe"):
            en = self.bit(cell["connections"]["EN"][0])
            if not _param(cell, "EN_POLARITY", 1):
                en ^= 1
            return d if en else q
        return d & ((1 << w) - 1)

    def _eval(self, name, cell):
        t = cell["type"]
        yw = _param(cell, "Y_WIDTH", len(cell["connections"].get("Y", [])))
        mask = (1 << yw) - 1
        asg, bsg = _param(cell, "A_SIGNED"), _param(cell, "B_SIGNED")

        def A(width=None, signed=None):
            return self.val(cell, "A", width, asg if signed is None else signed)

        def B(width=None, signed=None):
            return self.val(cell, "B", width, bsg if signed is None else signed)

        if t in ("$and", "$or", "$xor", "$xnor"):
            a, b = A(yw), B(yw)
            r = {"$and": a & b, "$or": a | b, "$xor": a ^ b, "$xnor": ~(a ^ b)}[t]
        elif t == "$not":
            r = ~A(yw)
        elif t == "$add":
            r = A(yw) + B(yw)
        elif t == "$sub":
            r = A(yw) - B(yw)
        elif t == "$neg":
            r = -A(yw)
        elif t == "$pos":
            r = A(yw)
        elif t in ("$eq", "$ne"):
            w = max(_param(cell, "A_WIDTH", 1), _param(cell, "B_WIDTH", 1))
            eq = A(w) == B(w)
            r = int(eq if t == "$eq" else not eq)
        elif t == "$reduce_and":
            n = len(cell["connections"]["A"])
            r = int(A() == (1 << n) - 1)
        elif t in ("$reduce_or", "$reduce_bool"):
            r = int(A() != 0)
        elif t in ("$reduce_xor", "$reduce_xnor"):
            r = bin(A()).count("1") & 1
            r = r if t == "$reduce_xor" else r ^ 1
        elif t == "$logic_not":
            r = int(A() == 0)
        elif t == "$logic_and":
            r = int(A() != 0 and B() != 0)
        elif t == "$logic_or":
            r = int(A() != 0 or B() != 0)
        elif t in ("$lt", "$le", "$gt", "$ge"):
            # Plain integer math, on purpose: `words.py` builds an LSB-first
            # ripple and this is a Python `<`. A reference that mirrored the
            # ripple would agree with a wrong ripple.
            w = max(_param(cell, "A_WIDTH", 1), _param(cell, "B_WIDTH", 1))
            a, b = A(w), B(w)               # each extended by its own flag, as $eq
            if asg and bsg:                 # Verilog: signed only when BOTH are
                a, b = _twos(a, w), _twos(b, w)
            r = int({"$lt": a < b, "$le": a <= b,
                     "$gt": a > b, "$ge": a >= b}[t])
        elif t in ("$shl", "$sshl", "$shr", "$sshr"):
            aw = _param(cell, "A_WIDTH", len(cell["connections"]["A"]))
            amt = self.val(cell, "B")       # words.py refuses a signed amount
            a = _twos(A(), aw) if (t == "$sshr" and asg) else A()
            # Python's >> on a negative int IS arithmetic, which is exactly
            # $sshr. Clamp the amount first so a wide B cannot ask for a
            # gigabyte of zeros before the mask throws them away.
            amt = min(amt, max(aw, yw) + 1)
            r = (a << amt) if t in ("$shl", "$sshl") else (a >> amt)
        elif t == "$mux":
            r = B(yw) if self.bit(cell["connections"]["S"][0]) else A(yw)
        elif t == "$pmux":
            w = _param(cell, "WIDTH", 1)
            r = A(w)
            b = self.val(cell, "B")
            for i in range(len(cell["connections"]["S"])):
                if self.bit(cell["connections"]["S"][i]):
                    r = (b >> (i * w)) & ((1 << w) - 1)     # highest set bit wins
        else:
            raise AssertionError(f"reference simulator lacks {t!r} ({name})")
        self.put(cell, "Y", r & mask)


# -- subject: the emitted $sop netlist ----------------------------------------


class SopSim:
    def __init__(self, mod):
        self.mod = mod
        self.drv = {}
        for name, c in mod["cells"].items():
            for port, d in c["port_directions"].items():
                if d == "output":
                    for b in c["connections"][port]:
                        if isinstance(b, int):
                            self.drv[b] = (name, c)

    def run(self, env):
        self.env = dict(env)
        self.busy = set()
        return self

    def bit(self, b):
        if isinstance(b, str):
            return 1 if b == "1" else 0
        if b in self.env:
            return self.env[b]
        name, cell = self.drv[b]
        assert name not in self.busy, f"combinational loop at {name}"
        self.busy.add(name)
        t = cell["type"]
        if t == "$sop":
            A = cell["connections"]["A"]
            W, D = _param(cell, "WIDTH"), _param(cell, "DEPTH")
            T = cell["parameters"]["TABLE"][::-1]
            v = 0
            for d in range(D):
                row = T[d * 2 * W:(d + 1) * 2 * W]
                term = 1
                for i in range(W):
                    neg, pos = row[2 * i], row[2 * i + 1]
                    x = self.bit(A[i])
                    if (pos == "1" and not x) or (neg == "1" and x):
                        term = 0
                        break
                v |= term
            r = v
        elif t == "$_NOT_":
            r = self.bit(cell["connections"]["A"][0]) ^ 1
        elif t == "$_TBUF_":
            r = self.bit(cell["connections"]["A"][0])
        else:
            raise AssertionError(f"unexpected emitted cell {t!r}")
        self.busy.discard(name)
        self.env[b] = r
        return r


# -- the comparison -----------------------------------------------------------


def _gate_registers(gate):
    """Emitted register cells keyed by ``Q`` net."""
    out = {}
    for name, c in gate["cells"].items():
        if c["type"].startswith("$_DFF"):
            out[c["connections"]["Q"][0]] = (name, c)
    return out


def _gold_latches(gold):
    """Gold-side ``$dlatch`` cells keyed by Q net."""
    out = {}
    for name, c in gold["cells"].items():
        if c["type"] in LATCHES:
            for i, b in enumerate(c["connections"]["Q"]):
                if isinstance(b, int):
                    out[b] = (name, c, i)
    return out


def _gate_latches(gate):
    """Emitted ``$_DLATCH_*`` cells keyed by Q net."""
    return {c["connections"]["Q"][0]: (name, c)
            for name, c in gate["cells"].items()
            if c["type"].startswith("$_DLATCH")}


def _gold_registers(gold):
    out = {}
    for name, c in gold["cells"].items():
        if c["type"] in REGISTERS:
            for i, b in enumerate(c["connections"]["Q"]):
                if isinstance(b, int):
                    out[b] = (name, c, i)
    return out


def _read_bits(mod):
    out = set()
    for c in mod["cells"].values():
        for port, d in c.get("port_directions", {}).items():
            if d == "input":
                out |= {b for b in c["connections"][port] if isinstance(b, int)}
    return out


def check_readback(gold, gate):
    """Every combinational output bit the RTL reads is read back by the emitted
    netlist, not re-derived. Returns how many such bits the design has.

    An output that folds to a constant or a single literal is exempt: `words.py`
    inlines those, and the function check above covers them."""
    stored = set()
    for c in gold["cells"].values():
        if c["type"] in REGISTERS + LATCHES + ("$tribuf",):
            for port, d in c["port_directions"].items():
                if d == "output":
                    stored |= {b for b in c["connections"][port] if isinstance(b, int)}
    outs = {b for p in gold["ports"].values() if p["direction"] == "output"
            for b in p["bits"] if isinstance(b, int)}
    el = words.Elaborator(gold)
    want = set()
    for b in sorted((outs & _read_bits(gold)) - stored):
        x = el.port_expr(b)
        if not (x[0] in ("c", "b") or (x[0] == "n" and x[1][0] == "b")):
            want.add(b)
    missing = want - _read_bits(gate)
    assert not missing, (f"output bit(s) {sorted(missing)} are re-derived by "
                         f"their readers instead of read back")
    return len(want)


def check_structure(gold, gate):
    """Every register survived, with the same clock and the same async control."""
    g, w = _gold_registers(gold), _gate_registers(gate)
    assert set(g) == set(w), (
        f"register set changed: gold-only {sorted(set(g) - set(w))}, "
        f"emitted-only {sorted(set(w) - set(g))}")
    for q, (gname, gc, i) in g.items():
        _, wc = w[q]
        assert wc["connections"]["C"][0] == gc["connections"]["CLK"][0], \
            f"{gname}[{i}]: clock net changed"
        if gc["type"] in ("$adff", "$adffe"):
            aval = gc["parameters"].get("ARST_VALUE", "0")[::-1]
            one = i < len(aval) and aval[i] == "1"
            # An ENABLED register keeps its enable on the cell's `E` net as well
            # as folded into D, so it emits the `$_DFFE_*` flavour.
            # The async-reset VALUE — the thing this line is checking — is the
            # same either way; only the presence of `E` differs.
            # The clock EDGE rides in the flavour letter: `P` for posedge, `N`
            # for negedge. It must TRACK the source cell's
            # CLK_POLARITY, not merely be one of the accepted spellings —
            # emitting `P` for a negedge register would produce a bitstream that
            # fits, verifies, and clocks on the wrong edge.
            e = "P" if _param(gc, "CLK_POLARITY", 1) else "N"
            if gc["type"] == "$adffe":
                want = f"$_DFFE_{e}P1P_" if one else f"$_DFFE_{e}P0P_"
            else:
                want = f"$_DFF_{e}P1_" if one else f"$_DFF_{e}P0_"
            assert wc["type"] == want, \
                f"{gname}[{i}]: async reset value became {wc['type']}, want {want}"
            r = wc["connections"]["R"][0]
            arst = gc["connections"]["ARST"][0]
            if _param(gc, "ARST_POLARITY", 1):
                assert r == arst, f"{gname}[{i}]: active-high reset was rewired"
            else:                                # inverted into an active-high R
                inv = gate["cells"][[n for n, c in gate["cells"].items()
                                     if c["type"] == "$sop"
                                     and c["connections"]["Y"] == [r]][0]]
                assert inv["connections"]["A"] == [arst] \
                    and inv["parameters"]["TABLE"] == "01", \
                    f"{gname}[{i}]: active-low reset is not a clean inversion"
        else:
            e = "P" if _param(gc, "CLK_POLARITY", 1) else "N"
            want = f"$_DFFE_{e}P_" if gc["type"] == "$dffe" else f"$_DFF_{e}_"
            assert wc["type"] == want, (
                f"{gname}[{i}]: gained a reset, or the clock edge is wrong "
                f"({wc['type']}, want {want})")
        # An enabled register must keep the enable on its `E` net — that net is
        # what lets the packer move the enable onto PT4. It is carried
        # IN ADDITION to the fold into D, which is why `check_function` above
        # still sees the same next state either way.
        if gc["type"] in ("$dffe", "$adffe"):
            assert "E" in wc["connections"], \
                f"{gname}[{i}]: enabled register lost its E net"

    # Latches: same survival + rewiring checks, and two that registers do not
    # need. The GATE must land on `E`, which is where yosys's own `$_DLATCH_P_`
    # carries it -- the netlist has to read back into yosys for
    # `test_words_equiv` to prove anything about it, and yosys validates the
    # ports of its internal cell types. `pack._clock_net` is what maps that onto
    # the macrocell's clock input, which is where the gate physically goes.
    gl, wl = _gold_latches(gold), _gate_latches(gate)
    assert set(gl) == set(wl), (
        f"latch set changed: gold-only {sorted(set(gl) - set(wl))}, "
        f"emitted-only {sorted(set(wl) - set(gl))}")
    for q, (gname, gc, i) in gl.items():
        _, wc = wl[q]
        assert wc["type"] == "$_DLATCH_P_", \
            f"{gname}[{i}]: emitted {wc['type']}, want $_DLATCH_P_"
        assert _param(gc, "EN_POLARITY", 1), \
            f"{gname}[{i}]: an active-low gate should have been refused"
        assert wc["connections"]["E"][0] == gc["connections"]["EN"][0], \
            f"{gname}[{i}]: the gate is not on E"
        assert "C" not in wc["connections"], \
            f"{gname}[{i}]: a latch has no clock port; the gate is E"
    return len(g)


def check_function(gold, gate, trials=400, seed=20260727):
    rnd = random.Random(seed)
    leaves = sorted(_leaves(gold))
    assert _leaves(gate) >= set(leaves), "the emitted netlist lost a boundary net"
    greg, wreg = _gold_registers(gold), _gate_registers(gate)

    gold_pads, gate_pads = {}, {}
    for c in gold["cells"].values():
        if c["type"] == "$tribuf":
            for i, y in enumerate(c["connections"]["Y"]):
                gold_pads[y] = (c["connections"]["A"][i],
                                c["connections"]["EN"][0])
    for c in gate["cells"].values():
        if c["type"] == "$_TBUF_":
            gate_pads[c["connections"]["Y"][0]] = (c["connections"]["A"][0],
                                                   c["connections"]["E"][0])
    assert set(gold_pads) == set(gate_pads), "tri-state pad set changed"

    # Each side's OWN port bits. `translate` legitimately re-points a port: a
    # bare pass-through gets a fresh net (to avoid a `Y = Y` self-loop), and a
    # cone that folds to a constant becomes the literal "0"/"1" (item 3/4). Both
    # leave the gold net undriven on the gate side, so comparing gold's bit
    # against the gate netlist reads a net that is not there.
    outs = []
    for pn, p in gold["ports"].items():
        if p["direction"] == "output":
            gbits = gate["ports"][pn]["bits"]
            outs += [(f"{pn}[{i}]", b, gbits[i]) for i, b in enumerate(p["bits"])]

    glat, wlat = _gold_latches(gold), _gate_latches(gate)
    gs, ws = WordSim(gold), SopSim(gate)
    for t in range(trials):
        env = {b: rnd.getrandbits(1) for b in leaves}
        nxt = gs.run(env)
        ws.run(env)
        for q, (gname, gc, i) in greg.items():
            want = (nxt[gname] >> i) & 1
            got = ws.bit(wreg[q][1]["connections"]["D"][0])
            assert got == want, (
                f"trial {t}: register {gname}[{i}] (net {q}) next state "
                f"{got} != {want}")
        for q, (gname, gc, i) in glat.items():
            # The RAW D, both sides. `words.py` must NOT fold the gate in: a
            # folded `EN ? D : Q` differs from D on every vector where the gate
            # is shut and D disagrees with the held value, which is where this
            # bites.
            want = (gs.val(gc, "D") >> i) & 1
            got = ws.bit(wlat[q][1]["connections"]["D"][0])
            assert got == want, (
                f"trial {t}: latch {gname}[{i}] (net {q}) D {got} != {want} "
                f"-- the gate looks folded into the cone")
        for pad, (ga, gen) in gold_pads.items():
            wa, wen = gate_pads[pad]
            assert ws.bit(wa) == gs.bit(ga), f"trial {t}: pad {pad} data differs"
            assert ws.bit(wen) == gs.bit(gen), f"trial {t}: pad {pad} OE differs"
        for label, gb, wb in outs:
            assert ws.bit(wb) == gs.bit(gb), f"trial {t}: output {label} differs"
    return len(leaves), trials


def main():
    designs = [(p.stem.replace(".word", ""), p) for p in word_netlists()]

    failures = 0
    readback = {}
    for name, path in designs:
        try:
            _, gate = elaborate(path)
            import json
            gold = [m for m in json.load(open(path))["modules"].values()
                    if "blackbox" not in m.get("attributes", {})][0]
            nreg = check_structure(gold, gate)
            nread = check_readback(gold, gate)
            readback[name] = (path, nread)
            nleaf, trials = check_function(gold, gate)
            nlat = len(_gold_latches(gold))
            print(f"  ok  {name:14s} {nreg:3d} registers, {nlat:2d} latches, "
                  f"{nleaf:3d} boundary nets, {nread:2d} outputs read back, "
                  f"{trials} random vectors")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {name}: {e}")

    # Mutation check: with the subtract identity broken, the gate must fail.
    #
    # It MUST run on a design that actually contains a `$add`/`$sub`. This used
    # to take `designs[-1]` and assume the last one did; adding designs changed
    # the glob order, the mutation landed on a design with no adder, and the
    # no-op mutation "survived" - reporting the gate as blind when the construct
    # was simply never exercised. Pick by content, and treat "nothing to mutate"
    # as a failure of the suite rather than a pass.
    def _has_addsub(p):
        import json
        for m in json.load(open(p))["modules"].values():
            if "blackbox" in m.get("attributes", {}):
                continue
            if any(c["type"] in ("$add", "$sub")
                   for c in m.get("cells", {}).values()):
                return True
        return False

    cands = [(n, p) for n, p in designs if _has_addsub(p)]
    if not cands:
        print("  FAIL mutation check: no design in the corpus contains a "
              "$add/$sub, so the subtract decomposition is untested")
        print("FAIL")
        return 1
    name, path = cands[-1]
    original = words.Elaborator._addsub
    words.Elaborator._addsub = lambda self, cell, sub: list(
        reversed(original(self, cell, sub)))
    try:
        _, gate = elaborate(path)
        import json
        gold = [m for m in json.load(open(path))["modules"].values()
                if "blackbox" not in m.get("attributes", {})][0]
        check_function(gold, gate, trials=40)
        print(f"  FAIL mutation check: a broken $sub still passed on {name}")
        failures += 1
    except AssertionError:
        print("  ok  mutation    broken $sub decomposition is caught")
    finally:
        words.Elaborator._addsub = original

    # Mutation check: with outputs looked through again, the read-back check
    # must fail -- on a design that has one.
    cands = [(n, p) for n, (p, k) in readback.items() if k]
    if not cands:
        print("  FAIL read-back check: no design reads a combinational output, "
              "so the check is untested")
        failures += 1
    else:
        name, path = cands[0]
        original = words.Elaborator.expr
        words.Elaborator.expr = words.Elaborator.port_expr
        try:
            _, gate = elaborate(path)
            import json
            gold = [m for m in json.load(open(path))["modules"].values()
                    if "blackbox" not in m.get("attributes", {})][0]
            check_readback(gold, gate)
            print(f"  FAIL mutation check: looking through outputs still passed "
                  f"on {name}")
            failures += 1
        except AssertionError:
            print(f"  ok  mutation    looking through outputs is caught ({name})")
        finally:
            words.Elaborator.expr = original

    print("FAIL" if failures else "PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
