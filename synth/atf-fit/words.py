#!/usr/bin/env python3
"""Word-level front end — Yosys `$sub`/`$eq`/`$mux`/`$dff` netlist → `$sop` netlist.

**Why this exists.** `synth_atf.ys` runs `techmap; abc -sop`. `techmap` lowers a
subtract to a ripple of two-input gates and `abc` then re-covers that ripple, so
by the time the packer sees `tests/spichip`'s divider there is no longer a
counter there — only a 2-level cover whose bits cost 18-31 product terms each,
against 3-5 in a hand-factored form. Every pass downstream of that (technology
mapping, foldback extraction, resubstitution) is an attempt to recover structure
that was thrown away upstream. This module does not throw it away.

`synth_word.ys` stops before the lowering and hands us word-level cells. Here
each one is elaborated **bit by bit into an expression DAG**, using the identity
that makes it cheap on this fabric:

* a **subtract by one** is `q[k] ^ borrow[k]` with `borrow[k] = ~q[0]&…&~q[k-1]`
  — a *cube*, and cubes are free (a product term holds ~40 literals);
* an **equality against a constant** is one cube;
* a **mux** is two product terms: a hold/load/advance register;
* a **clock enable** is a mux back onto the register's own Q.

The result is written back out in the *same* vocabulary the packer already reads
(`$sop`, `$_NOT_`, `$_DFF_P_`/`$_DFF_PP0_`/`$_DFF_PP1_`, `$_TBUF_`), so nothing
downstream changes: mapping, flattening, cascade, foldback publishing, placement
and assembly all run the same way, on a better decomposition.

Usage::

    python3 words.py build/spichip.word.json -o build/spichip.sop.json
"""

import argparse
import json
import sys
from pathlib import Path

__all__ = ["WordError", "elaborate", "translate"]


class WordError(Exception):
    pass


# -- expression DAG -----------------------------------------------------------
#
# Hash-consed tuples so identical sub-expressions (every bit of the borrow chain
# shares its prefix) are the same object and get one cell between them:
#
#   ('c', 0|1)      constant
#   ('b', bit)      a boundary net — primary input, register Q, or a pad read back
#   ('n', x)        NOT
#   ('a', (x, …))   AND     (never empty, never a single child)
#   ('o', (x, …))   OR
#   ('x', (a, b))   XOR
#
# The constructors below fold constants and do the small algebraic simplifications
# `proc`'s mux trees need, so constants never reach the emitter.

ZERO = ("c", 0)
ONE = ("c", 1)


def _key(x):
    """Deterministic total order over expressions (they mix ints and strings)."""
    return repr(x)


def mk_not(x):
    if x[0] == "c":
        return ("c", 1 - x[1])
    if x[0] == "n":
        return x[1]
    return ("n", x)


def _flatten(op, xs):
    out = []
    for x in xs:
        if x[0] == op:
            out.extend(x[1])
        else:
            out.append(x)
    return out


def mk_and(xs):
    xs = _flatten("a", xs)
    seen = {}
    for x in xs:
        if x == ZERO:
            return ZERO
        if x == ONE:
            continue
        if mk_not(x) in seen:
            return ZERO                      # x & ~x
        seen[x] = True
    xs = sorted(seen, key=_key)
    if not xs:
        return ONE
    if len(xs) == 1:
        return xs[0]
    return ("a", tuple(xs))


def mk_or(xs):
    xs = _flatten("o", xs)
    seen = {}
    for x in xs:
        if x == ONE:
            return ONE
        if x == ZERO:
            continue
        if mk_not(x) in seen:
            return ONE                       # x | ~x
        seen[x] = True
    xs = _simplify_or(sorted(seen, key=_key))
    if not xs:
        return ZERO
    if len(xs) == 1:
        return xs[0]
    return ("o", tuple(xs))


def _as_cube(x):
    """``x`` as a set of literals if it is a literal or an AND of literals, else
    None. A literal is ``('b', bit)`` or its negation."""
    lits = x[1] if x[0] == "a" else (x,)
    out = set()
    for l in lits:
        if l[0] == "b":
            out.add((l[1], True))
        elif l[0] == "n" and l[1][0] == "b":
            out.add((l[1][1], False))
        else:
            return None
    return frozenset(out)


def _from_cube(cube):
    return mk_and([("b", b) if pol else mk_not(("b", b)) for b, pol in cube])


def _simplify_or(xs):
    """Absorption and single-literal merging over the AND-of-literals children.

    `proc` builds a mux tree per assignment, so an OR routinely arrives as
    `sel·~A0·rest + sel·A0·rest` — two cubes differing in one literal's polarity,
    which is one cube. Without this the tri-state enable would reach the packer
    as a two-term cover and be rejected (the fabric's OE is a single product
    term), and every downstream cover would start out wider than it needs to be.
    `abc` does this too; it is the one thing worth keeping from it.

    Children that are not cubes are left alone — they are named nodes, and
    deciding whether to inline one is the mapper's job, not ours.
    """
    cubes, other = [], []
    for x in xs:
        c = _as_cube(x)
        (cubes if c is not None else other).append(c if c is not None else x)
    changed = True
    while changed:
        changed = False
        # merge: two cubes differing in exactly one literal's polarity
        for i in range(len(cubes)):
            for j in range(i + 1, len(cubes)):
                a, b = cubes[i], cubes[j]
                diff = a ^ b
                if len(diff) == 2:
                    (b1, p1), (b2, p2) = tuple(diff)
                    if b1 == b2 and p1 != p2:
                        cubes[i] = a - diff
                        del cubes[j]
                        changed = True
                        break
            if changed:
                break
        if changed:
            continue
        # absorption: drop any cube another cube already covers
        for i in range(len(cubes)):
            for j in range(len(cubes)):
                if i != j and cubes[j] <= cubes[i]:
                    del cubes[i]
                    changed = True
                    break
            if changed:
                break
    if frozenset() in cubes:
        return [ONE]
    return sorted([_from_cube(c) for c in cubes] + other, key=_key)


def mk_xor(a, b):
    if a[0] == "c":
        return b if a[1] == 0 else mk_not(b)
    if b[0] == "c":
        return a if b[1] == 0 else mk_not(a)
    if a == b:
        return ZERO
    if a == mk_not(b):
        return ONE
    # Keep the XOR polarity canonical: ~a ^ b == a ^ ~b == ~(a ^ b).
    inv = 0
    if a[0] == "n":
        a, inv = a[1], inv ^ 1
    if b[0] == "n":
        b, inv = b[1], inv ^ 1
    node = ("x", tuple(sorted((a, b), key=_key)))
    return mk_not(node) if inv else node


def mk_mux(s, a, b):
    """``s ? b : a`` — Yosys `$mux` polarity."""
    if s == ZERO:
        return a
    if s == ONE:
        return b
    if a == b:
        return a
    if a == ZERO:
        return mk_and([s, b])
    if b == ZERO:
        return mk_and([mk_not(s), a])
    if a == ONE:
        return mk_or([mk_not(s), b])
    if b == ONE:
        return mk_or([s, a])
    if a == mk_not(b):
        return mk_xor(s, a)
    return mk_or([mk_and([mk_not(s), a]), mk_and([s, b])])


# -- word-level cell elaboration ----------------------------------------------

_CONST = {"0": ZERO, "1": ONE, "x": ZERO, "z": ZERO}

# Cells whose outputs are boundaries: the elaborator stops here and the bit
# becomes a leaf. Registers are a sequential boundary; a tri-state pad is read
# back through the array, so its Y is a leaf too.
_REGISTERS = ("$dff", "$adff", "$dffe", "$adffe")

# A transparent latch is a sequential boundary for the same reason a register is,
# and on this fabric it is the SAME macrocell: `always @* if (en)` and the same
# design written `always @(posedge en)` differ by exactly ONE fuse -- `storage`,
# dff <-> latch.
# So the gate travels the CLOCK path, and `C` is the right port to carry it on:
# everything downstream -- global-net vs product-term selection, placement,
# routing -- is the register machinery unchanged.
_LATCHES = ("$dlatch",)
_BOUNDARY = _REGISTERS + _LATCHES + ("$tribuf",)


class Elaborator:
    """Bit-blast a word-level module into expression DAGs over boundary nets."""

    def __init__(self, mod):
        self.mod = mod
        self.cells = mod["cells"]
        self.drv = {}
        for name, c in self.cells.items():
            for port, d in c.get("port_directions", {}).items():
                for i, b in enumerate(c["connections"][port]):
                    if d == "output" and isinstance(b, int):
                        self.drv[b] = (name, c, port, i)
        self.memo = {}
        self.stack = []
        # A combinational OUTPUT bit is a boundary to everything but its own
        # port: logic that reads an output reads that output's
        # macrocell back, as the RTL says, instead of a private copy of its
        # cone. `zero = (y == 0)` in `examples/alu` was re-derived from a, b and
        # op through the adder -- a cone over 80 product terms, where y's four
        # macrocells already hold the answer.
        self.out_bits = {b for p in mod["ports"].values()
                         if p["direction"] == "output"
                         for b in p["bits"] if isinstance(b, int)}

    # -- signal helpers --
    def bits(self, cell, port):
        return self.cells[cell]["connections"][port] if isinstance(cell, str) \
            else cell["connections"][port]

    def expr(self, bit):
        """Expression for one net bit, as a reader sees it."""
        if bit in self.out_bits and bit in self.drv:
            x = self.port_expr(bit)
            # A constant or a single literal stays inline: the port of a
            # constant is re-pointed at yosys's "0"/"1" and its net left
            # undriven, and reading an alias back would only add a feedback.
            if x[0] in ("c", "b") or (x[0] == "n" and x[1][0] == "b"):
                return x
            return ("b", bit)                            # read the output back
        return self.port_expr(bit)

    def port_expr(self, bit):
        """Expression for one net bit, looking through it even when it is an
        output port -- only the port's own driver asks for this."""
        if isinstance(bit, str):
            if bit not in _CONST:
                raise WordError(f"unhandled constant bit {bit!r}")
            return _CONST[bit]
        if bit in self.memo:
            return self.memo[bit]
        hit = self.drv.get(bit)
        if hit is None:
            return ("b", bit)                            # primary input
        name, cell, port, idx = hit
        if cell["type"] in _BOUNDARY:
            return ("b", bit)                            # register Q / pad
        if bit in self.stack:
            raise WordError(f"combinational loop through net {bit}")
        self.stack.append(bit)
        try:
            out = self._cell(name, cell)
        finally:
            self.stack.pop()
        for i, b in enumerate(cell["connections"][port]):
            if isinstance(b, int):
                self.memo[b] = out[i] if i < len(out) else ZERO
        return self.memo[bit]

    def vec(self, cell, port, width=None, signed=False):
        """Port as a list of expressions, zero/sign-extended to ``width``."""
        bits = [self.expr(b) for b in cell["connections"][port]]
        if width is not None:
            fill = bits[-1] if (signed and bits) else ZERO
            bits = bits[:width] + [fill] * max(0, width - len(bits))
        return bits

    def _p(self, cell, name, default=0):
        v = cell.get("parameters", {}).get(name)
        if v is None:
            return default
        return int(v, 2) if isinstance(v, str) else int(v)

    def _cell(self, name, cell):
        """Elaborate one cell → list of expressions, one per output bit."""
        t = cell["type"]
        fn = getattr(self, "_c" + t.replace("$", "_"), None)
        if fn is None:
            raise WordError(f"cell {name} has unsupported type {t!r} — "
                            "add an elaborator or lower it in synth_word.ys")
        return fn(cell)

    # -- bitwise --
    def _widths(self, cell):
        yw = self._p(cell, "Y_WIDTH", len(cell["connections"].get("Y", [])))
        return yw, self._p(cell, "A_SIGNED"), self._p(cell, "B_SIGNED")

    def _c_not(self, cell):
        yw, asg, _ = self._widths(cell)
        return [mk_not(x) for x in self.vec(cell, "A", yw, asg)]

    def _bitwise(self, cell, op):
        yw, asg, bsg = self._widths(cell)
        a = self.vec(cell, "A", yw, asg)
        b = self.vec(cell, "B", yw, bsg)
        return [op(x, y) for x, y in zip(a, b)]

    def _c_and(self, cell):
        return self._bitwise(cell, lambda x, y: mk_and([x, y]))

    def _c_or(self, cell):
        return self._bitwise(cell, lambda x, y: mk_or([x, y]))

    def _c_xor(self, cell):
        return self._bitwise(cell, mk_xor)

    def _c_xnor(self, cell):
        return self._bitwise(cell, lambda x, y: mk_not(mk_xor(x, y)))

    # -- reductions --
    def _pad(self, exprs, cell):
        return exprs + [ZERO] * (self._p(cell, "Y_WIDTH", 1) - 1)

    def _c_reduce_and(self, cell):
        return self._pad([mk_and(self.vec(cell, "A"))], cell)

    def _c_reduce_or(self, cell):
        return self._pad([mk_or(self.vec(cell, "A"))], cell)

    _c_reduce_bool = _c_reduce_or

    def _c_reduce_xor(self, cell):
        acc = ZERO
        for x in self.vec(cell, "A"):
            acc = mk_xor(acc, x)
        return self._pad([acc], cell)

    def _c_reduce_xnor(self, cell):
        return self._pad([mk_not(self._c_reduce_xor(cell)[0])], cell)

    def _c_logic_not(self, cell):
        return self._pad([mk_and([mk_not(x) for x in self.vec(cell, "A")])], cell)

    def _c_logic_and(self, cell):
        return self._pad([mk_and([mk_or(self.vec(cell, "A")),
                                  mk_or(self.vec(cell, "B"))])], cell)

    def _c_logic_or(self, cell):
        return self._pad([mk_or(self.vec(cell, "A") + self.vec(cell, "B"))], cell)

    # -- compares: a cube when one side is constant, which is the common case --
    def _c_eq(self, cell):
        w = max(self._p(cell, "A_WIDTH", 1), self._p(cell, "B_WIDTH", 1))
        asg, bsg = self._p(cell, "A_SIGNED"), self._p(cell, "B_SIGNED")
        a = self.vec(cell, "A", w, asg)
        b = self.vec(cell, "B", w, bsg)
        return self._pad([mk_and([mk_not(mk_xor(x, y)) for x, y in zip(a, b)])],
                         cell)

    def _c_ne(self, cell):
        return self._pad([mk_not(self._c_eq(cell)[0])], cell)

    # -- magnitude compares --
    def _cmp_operands(self, cell):
        """A and B at a common width, biased so an UNSIGNED compare is correct.

        Verilog compares as signed only when BOTH operands are signed. Once each
        side is extended by its own flag, a signed compare is exactly the unsigned
        compare of the two values with their sign bits flipped (the usual bias by
        2^(w-1)) -- so the comparator below has no signed case in it at all.

        The `asg and bsg` guard is DEFENSIVE and cannot be exercised: on
        `designs/wordops`, yosys resolves Verilog's mixed-sign
        rule when it builds the cell and only ever emits (0,0) or (1,1).
        `$signed(a) < b` arrives as a plain unsigned compare. Left as written
        because it is the correct reading of the two flags, not because a test
        covers it.
        """
        w = max(self._p(cell, "A_WIDTH", 1), self._p(cell, "B_WIDTH", 1))
        asg, bsg = self._p(cell, "A_SIGNED"), self._p(cell, "B_SIGNED")
        a = self.vec(cell, "A", w, asg)
        b = self.vec(cell, "B", w, bsg)
        if asg and bsg and w:
            a[-1], b[-1] = mk_not(a[-1]), mk_not(b[-1])
        return a, b

    def _lt(self, a, b):
        """Unsigned ``a < b``, LSB-first ripple:

            lt_i = (~a_i & b_i) | ((a_i == b_i) & lt_{i-1})

        Deliberately NOT a subtract. `_addsub` would build the whole borrow chain
        and then throw away everything but the final carry; this form collapses
        instead. Against a CONSTANT -- `a < 10`, which is the case that actually
        shows up in RTL -- every `b_i` folds, each level reduces to a literal or
        vanishes, and `mk_and`/`mk_or` share the prefixes, so the result is a
        couple of cubes rather than an adder.
        """
        lt = ZERO
        for x, y in zip(a, b):
            lt = mk_or([mk_and([mk_not(x), y]),
                        mk_and([mk_not(mk_xor(x, y)), lt])])
        return lt

    def _c_lt(self, cell):
        a, b = self._cmp_operands(cell)
        return self._pad([self._lt(a, b)], cell)

    def _c_gt(self, cell):
        a, b = self._cmp_operands(cell)
        return self._pad([self._lt(b, a)], cell)

    def _c_ge(self, cell):
        a, b = self._cmp_operands(cell)
        return self._pad([mk_not(self._lt(a, b))], cell)

    def _c_le(self, cell):
        a, b = self._cmp_operands(cell)
        return self._pad([mk_not(self._lt(b, a))], cell)

    # -- shifts --
    def _shift(self, cell, right, sign_fill):
        """Barrel shift: one mux stage per significant bit of B.

        A CONSTANT shift amount costs nothing -- `mk_mux` folds a constant select
        away, so `a >> 2` is pure renaming of bits and no logic is emitted at all.
        A variable amount costs log2(width) mux stages, which is the same shape
        the gate-level path would produce, built here so the rest of the word
        structure survives.
        """
        yw = self._p(cell, "Y_WIDTH", len(cell["connections"]["Y"]))
        aw = self._p(cell, "A_WIDTH", len(cell["connections"]["A"]))
        asg = self._p(cell, "A_SIGNED")
        if self._p(cell, "B_SIGNED"):
            raise WordError(
                f"{cell['type']} with a SIGNED shift amount is not supported -- "
                "a negative amount reverses the direction, which is a different "
                "cell. Make the shift amount unsigned.")
        width = max(aw, yw, 1)
        a = self.vec(cell, "A", width, asg)
        fill = a[aw - 1] if (sign_fill and aw) else ZERO
        b = self.vec(cell, "B")
        # Only the low ceil(log2(width)) bits can produce a PARTIAL shift; any
        # higher bit set shifts every bit out, so those collapse to one guard
        # instead of doubling the barrel for amounts that cannot be useful.
        nsig = max(1, (width - 1).bit_length())
        cur = list(a)
        for k, sel in enumerate(b[:nsig]):
            d = 1 << k
            if right:
                sh = [cur[i + d] if i + d < width else fill for i in range(width)]
            else:
                sh = [cur[i - d] if i - d >= 0 else ZERO for i in range(width)]
            cur = [mk_mux(sel, c, t) for c, t in zip(cur, sh)]
        over = mk_or(b[nsig:]) if len(b) > nsig else ZERO
        if over != ZERO:
            flushed = fill if right else ZERO
            cur = [mk_mux(over, c, flushed) for c in cur]
        return cur[:yw]

    def _c_shl(self, cell):
        return self._shift(cell, right=False, sign_fill=False)

    _c_sshl = _c_shl                       # left shifts fill with 0 either way

    def _c_shr(self, cell):
        return self._shift(cell, right=True, sign_fill=False)

    def _c_sshr(self, cell):
        return self._shift(cell, right=True,
                           sign_fill=bool(self._p(cell, "A_SIGNED")))

    # -- mux family --
    def _c_mux(self, cell):
        s = self.expr(cell["connections"]["S"][0])
        a, b = self.vec(cell, "A"), self.vec(cell, "B")
        return [mk_mux(s, x, y) for x, y in zip(a, b)]

    def _c_pmux(self, cell):
        """Yosys `$pmux`: `Y = A` when `S == 0`, else the `B` chunk of a set `S`
        bit — the **highest** set bit wins (simlib's last-assignment order).
        Written with that priority explicitly so a non-one-hot `S` is still
        exact; the extra literals are free on this fabric."""
        w = self._p(cell, "WIDTH", 1)
        sel = self.vec(cell, "S")
        a = self.vec(cell, "A", w)
        b = self.vec(cell, "B")
        out = list(a)
        for i, s in enumerate(sel):                      # low → high: later wins
            chunk = b[i * w:(i + 1) * w]
            out = [mk_mux(s, o, c) for o, c in zip(out, chunk)]
        return out

    # -- arithmetic: the whole point of this module --
    def _addsub(self, cell, subtract):
        """Ripple add/subtract, carry expressed as a cube wherever it collapses to
        one. For the `-1` that every down-counter is, `B = 1` makes the carry-in
        chain `~a[0] & … & ~a[k-1]` — one cube per bit, and `mk_and` shares the
        prefixes, so the whole borrow chain is k cells of one term each."""
        yw = self._p(cell, "Y_WIDTH", len(cell["connections"]["Y"]))
        asg, bsg = self._p(cell, "A_SIGNED"), self._p(cell, "B_SIGNED")
        a = self.vec(cell, "A", yw, asg)
        b = self.vec(cell, "B", yw, bsg)
        if subtract:
            b = [mk_not(x) for x in b]
        carry = ONE if subtract else ZERO
        out = []
        for x, y in zip(a, b):
            out.append(mk_xor(mk_xor(x, y), carry))
            carry = mk_or([mk_and([x, y]), mk_and([x, carry]), mk_and([y, carry])])
        return out

    def _c_add(self, cell):
        return self._addsub(cell, False)

    def _c_sub(self, cell):
        return self._addsub(cell, True)

    def _c_neg(self, cell):
        yw = self._p(cell, "Y_WIDTH", len(cell["connections"]["Y"]))
        a = self.vec(cell, "A", yw, self._p(cell, "A_SIGNED"))
        carry, out = ONE, []
        for x in a:
            x = mk_not(x)
            out.append(mk_xor(x, carry))
            carry = mk_and([x, carry])
        return out

    def _c_pos(self, cell):
        yw = self._p(cell, "Y_WIDTH", len(cell["connections"]["Y"]))
        return self.vec(cell, "A", yw, self._p(cell, "A_SIGNED"))


# -- emitting the `$sop` netlist ----------------------------------------------


def _table(rows, width):
    """`$sop` TABLE for ``rows`` (each a list of ``(index, 'P'|'N')``)."""
    flat = []
    for row in rows:
        bits = ["0"] * (2 * width)
        for i, pol in row:
            bits[2 * i + (1 if pol == "P" else 0)] = "1"
        flat.append("".join(bits))
    return "".join(flat)[::-1]


def _u32(n):
    return format(n, "032b")


class Emitter:
    """Turn expression DAGs into `$sop`/`$_NOT_`/`$_DFF_*`/`$_TBUF_` cells."""

    def __init__(self, mod):
        self.mod = mod
        self.cells = {}
        self.netnames = {}
        self.cache = {}
        used = [0]
        for src in (mod.get("netnames", {}).values(), mod["ports"].values()):
            for info in src:
                used += [b for b in info["bits"] if isinstance(b, int)]
        for c in mod["cells"].values():
            for bits in c["connections"].values():
                used += [b for b in bits if isinstance(b, int)]
        self.next_net = max(used) + 1
        self.serial = 0

    def net(self):
        self.next_net += 1
        return self.next_net - 1

    def add(self, name, type_, conns, dirs, params=None):
        self.cells[name] = {
            "hide_name": 1,
            "type": type_,
            "parameters": params or {},
            "attributes": {},
            "port_directions": dirs,
            "connections": conns,
        }

    def sop(self, rows, lits, label):
        """A `$sop` cell over ``lits`` (nets) with ``rows`` of ``(index, pol)``."""
        y = self.net()
        self.serial += 1
        name = f"$w${label}${self.serial}"
        self.add(name, "$sop", {"A": list(lits), "Y": [y]},
                 {"A": "input", "Y": "output"},
                 {"WIDTH": _u32(len(lits)), "DEPTH": _u32(len(rows)),
                  "TABLE": _table(rows, len(lits))})
        self.netnames[f"$w${label}${self.serial}$y"] = {
            "hide_name": 1, "bits": [y], "attributes": {}}
        return y

    # -- expression → (net, polarity) --
    def lit(self, x):
        if x[0] == "b":
            return x[1], "P"
        if x[0] == "n":
            net, pol = self.lit(x[1])
            return net, ("N" if pol == "P" else "P")
        if x[0] == "c":
            raise WordError("a constant reached the emitter — the fabric has no "
                            "constant-1 product term; fold it upstream")
        return self.cell(x), "P"

    def cell(self, x):
        """Net driving ``x``; one cell per distinct sub-expression (hash-consed)."""
        if x in self.cache:
            return self.cache[x]
        if x[0] == "a":
            lits = [self.lit(c) for c in x[1]]
            nets, rows = self._pack_lits(lits)
            y = self.sop([rows], nets, "and")
        elif x[0] == "o":
            lits = [self.lit(c) for c in x[1]]
            nets, rows = self._pack_lits(lits)
            y = self.sop([[r] for r in rows], nets, "or")
        elif x[0] == "x":
            (na, pa), (nb, pb) = self.lit(x[1][0]), self.lit(x[1][1])
            nets = [na, nb]
            flip = {"P": "N", "N": "P"}
            y = self.sop([[(0, pa), (1, flip[pb])], [(0, flip[pa]), (1, pb)]],
                         nets, "xor")
        else:
            raise WordError(f"cannot emit expression {x[0]!r}")
        self.cache[x] = y
        return y

    @staticmethod
    def _pack_lits(lits):
        """``[(net, pol)]`` → (distinct nets, row entries). A `$sop` addresses its
        inputs by index, so a net used twice gets one index."""
        nets, index, rows = [], {}, []
        for net, pol in lits:
            if net not in index:
                index[net] = len(nets)
                nets.append(net)
            rows.append((index[net], pol))
        return nets, rows

    def drive(self, x):
        """A net carrying ``x``, for somewhere that needs a net rather than a
        literal — a register's D, or a tri-state buffer's A/E. A negated literal
        gets a one-term ``$sop`` inverter; everything else is already a net."""
        net, pol = self.lit(x)
        if pol == "N":
            net = self.sop([[(0, "N")]], [net], "inv")
        return net


def _reset_net(em, arst_bit, polarity):
    """The `$_DFF_PP0_`/`PP1_` R input: active-high, so an active-low pin is
    inverted. `pack._reset_signal` accepts exactly one literal of one signal."""
    if polarity:
        return arst_bit
    return em.sop([[(0, "N")]], [arst_bit], "rstn")


def translate(mod):
    """Word-level module → a `$sop` netlist module the packer can read."""
    el = Elaborator(mod)
    em = Emitter(mod)

    port_bits = set()
    for p in mod["ports"].values():
        port_bits |= {b for b in p["bits"] if isinstance(b, int)}

    # -- registers --------------------------------------------------------
    for name, c in mod["cells"].items():
        if c["type"] not in _REGISTERS:
            continue
        t = c["type"]
        q = c["connections"]["Q"]
        d = el.vec(c, "D")
        en = None
        if t in ("$dffe", "$adffe"):
            e = el.expr(c["connections"]["EN"][0])
            en = e if el._p(c, "EN_POLARITY", 1) else mk_not(e)
        arst = None
        if t in ("$adff", "$adffe"):
            arst = c["connections"]["ARST"][0]
            aval = c["parameters"].get("ARST_VALUE", "0")[::-1]
            apol = el._p(c, "ARST_POLARITY", 1)
        # A NEGEDGE register is carried as the N-flavour cell, yosys's own
        # encoding, and resolved at the far end by the global clock net's
        # `invert` fuse -- one fuse per GCLK. Nothing here has to change shape
        # for it: the
        # polarity is a property of the CLOCK NET, not of the cone.
        pos = bool(el._p(c, "CLK_POLARITY", 1))
        clk = c["connections"]["CLK"][0]
        for i, qb in enumerate(q):
            if not isinstance(qb, int):
                continue
            nxt = d[i] if en is None else mk_mux(en, ("b", qb), d[i])
            if nxt == ("b", qb):
                raise WordError(f"{name} bit {i}: register holds forever")
            dnet = em.drive(nxt)
            conns = {"C": [clk], "D": [dnet], "Q": [qb]}
            dirs = {"C": "input", "D": "input", "Q": "output"}
            # An enable is carried BOTH ways: folded into D above (`EN ? D : Q`)
            # and, on `E`, as its own net. That is deliberate and it is a no-op
            # semantically -- gating the folded D by the same enable is
            # idempotent, `E ? (E ? D : Q) : Q == E ? D : Q` -- so every consumer
            # that ignores `E` sees exactly the netlist it saw before, and the
            # equivalence miter (`test_words_equiv.py`) is unaffected.
            #
            # What it buys: the packer can move the enable onto the macrocell's
            # real clock enable (PT4, `pt4_func=ce`) and take the fold back OUT of
            # the cover by cofactoring it at EN=1 (`pack._ce_cofactor`).
            # Doing that needs the enable as a routable net, which the fold alone
            # destroys -- once distributed through the cover there is nothing left
            # to point PT4 at. Emitting it here costs nothing if unused: the cells
            # are simply never reached from any output cone.
            if en is not None:
                conns["E"] = [em.drive(en)]
                dirs["E"] = "input"
            e = "P" if pos else "N"                # yosys clock-edge letter
            if arst is None:
                em.add(f"$w$ff${name}${i}",
                       f"$_DFFE_{e}P_" if en is not None else f"$_DFF_{e}_",
                       conns, dirs)
            else:
                one = i < len(aval) and aval[i] == "1"
                conns["R"] = [_reset_net(em, arst, apol)]
                dirs["R"] = "input"
                if en is not None:
                    em.add(f"$w$ff${name}${i}",
                           f"$_DFFE_{e}P1P_" if one else f"$_DFFE_{e}P0P_",
                           conns, dirs)
                else:
                    em.add(f"$w$ff${name}${i}",
                           f"$_DFF_{e}P1_" if one else f"$_DFF_{e}P0_",
                           conns, dirs)

    # -- transparent latches ----------------------------------------------
    # `$dlatch` is emitted as yosys's own `$_DLATCH_P_`, whose gate port is `E`
    # -- NOT `C`, even though on this fabric the gate travels the clock path
    # (see `_LATCHES` above). The port name is yosys's to choose: it validates
    # the ports of its internal cell types when it reads the netlist back, and
    # `test_words_equiv` reads it back to prove the rewrite. `pack._clock_net`
    # is where the two conventions meet.
    #
    # D is NOT folded with the gate the way a `$dffe` enable is -- a latch's hold
    # comes from the storage element, and folding `EN ? D : Q` into the cover
    # would ask the array for a combinational loop instead.
    for name, c in mod["cells"].items():
        if c["type"] not in _LATCHES:
            continue
        d = el.vec(c, "D")
        q = c["connections"]["Q"]
        if not el._p(c, "EN_POLARITY", 1):
            raise WordError(
                f"{name}: active-LOW latch gate is not supported -- write the "
                "gate active-high.")
        gate = c["connections"]["EN"][0]
        for i, qb in enumerate(q):
            if not isinstance(qb, int):
                continue
            em.add(f"$w$lat${name}${i}", "$_DLATCH_P_",
                   {"E": [gate], "D": [em.drive(d[i])], "Q": [qb]},
                   {"E": "input", "D": "input", "Q": "output"})

    # -- tri-state pads ---------------------------------------------------
    for name, c in mod["cells"].items():
        if c["type"] != "$tribuf":
            continue
        e = c["connections"]["EN"][0]
        enet = e if isinstance(e, str) else em.drive(el.expr(e))
        a = el.vec(c, "A")
        for i, yb in enumerate(c["connections"]["Y"]):
            # Constant data (`en ? 1'bz : 1'b0`, an open-drain pad) has no cell
            # behind it: pass yosys's own constant, as the SOP path does, and
            # `pack` gives the pad an empty cover.
            abit = str(a[i][1]) if a[i][0] == "c" else em.drive(a[i])
            em.add(f"$w$tbuf${name}${i}", "$_TBUF_",
                   {"A": [abit], "E": [enet], "Y": [yb]},
                   {"A": "input", "E": "input", "Y": "output"})

    # -- output ports not already driven by a register or a pad -----------
    driven = set()
    for c in em.cells.values():
        for port, d in c["port_directions"].items():
            if d == "output":
                driven |= {b for b in c["connections"][port] if isinstance(b, int)}
    # A net can be legitimately driven with no cell behind it: for a bare
    # pass-through (`assign Y = A;`) yosys merges the two port nets, so the
    # output port and the input port are literally the same bit and the driver
    # is the input PAD, not a cell.
    input_bits = set()
    for p in mod["ports"].values():
        if p["direction"] == "input":
            input_bits |= {b for b in p["bits"] if isinstance(b, int)}
    mod_netnames = mod.get("netnames", {})

    for pn, p in mod["ports"].items():
        if p["direction"] not in ("output", "inout"):
            continue
        for i, b in enumerate(p["bits"]):
            if not isinstance(b, int) or b in driven:
                continue
            x = el.port_expr(b)
            if x[0] == "c":
                # The cone folded to a CONSTANT. `a >> 2` on a 4-bit value leaves
                # two output bits that are simply 0, and `{1'b0, a} >> s` leaves
                # a top bit that never becomes anything else -- so this is the
                # ordinary result of a shift, not a pathological design.
                #
                # There is no constant product term on this fabric, so emitting a
                # cell is impossible and `em.lit` rightly refuses. Instead re-point
                # the port at yosys's OWN constant encoding (the literal string
                # "0"/"1" in the bit list) and let `pack` hand it a macrocell with
                # an empty cover -- the same mechanism as a port tied to a
                # constant in the RTL.
                p["bits"][i] = str(x[1])
                if pn in mod_netnames and i < len(mod_netnames[pn]["bits"]):
                    mod_netnames[pn]["bits"][i] = str(x[1])
                continue
            if x == ("b", b):
                if p["direction"] != "output" or b not in input_bits:
                    raise WordError(f"output {pn}[{i}] is undriven")
                # Pass-through: input pad -> array -> macrocell -> output pad.
                # The output side MUST get its own net. Buffering `b` onto `b`
                # would emit a self-loop (`Y = Y`) - the same defect that once
                # shipped in the GAL assembler - so allocate a fresh net and
                # re-point the port (and its public name) at it.
                y = em.net()
                em.add(f"$w$thru${pn}${i}", "$sop", {"A": [b], "Y": [y]},
                       {"A": "input", "Y": "output"},
                       {"WIDTH": _u32(1), "DEPTH": _u32(1),
                        "TABLE": _table([[(0, "P")]], 1)})
                p["bits"][i] = y
                if pn in mod_netnames and i < len(mod_netnames[pn]["bits"]):
                    mod_netnames[pn]["bits"][i] = y
                continue
            net, pol = em.lit(x)
            if pol == "N":
                em.add(f"$w$out${pn}${i}", "$_NOT_", {"A": [net], "Y": [b]},
                       {"A": "input", "Y": "output"})
            else:
                # A port that is a bare alias of another net: one-literal $sop.
                em.add(f"$w$out${pn}${i}", "$sop", {"A": [net], "Y": [b]},
                       {"A": "input", "Y": "output"},
                       {"WIDTH": _u32(1), "DEPTH": _u32(1),
                        "TABLE": _table([[(0, "P")]], 1)})

    # Keep the word-level names for every net that survived (ports, register Qs,
    # pads); the packer prefers public names, so nodes report as `div_cnt[3]`
    # rather than a serial number.
    live = set(port_bits) | driven
    for c in em.cells.values():
        for bits in c["connections"].values():
            live |= {b for b in bits if isinstance(b, int)}
    netnames = dict(em.netnames)
    for nn, info in mod.get("netnames", {}).items():
        if all(isinstance(b, int) and b in live for b in info["bits"]):
            netnames[nn] = info
    return {
        "attributes": dict(mod.get("attributes", {}), top=_u32(1)),
        "ports": mod["ports"],
        "cells": em.cells,
        "netnames": netnames,
    }


def elaborate(path):
    """Read a word-level netlist JSON, return ``(top_name, sop_module)``."""
    with open(path, encoding="utf-8") as f:
        modules = json.load(f)["modules"]
    tops = [(n, m) for n, m in modules.items()
            if not m.get("attributes", {}).get("blackbox")
            and "blackbox" not in m.get("attributes", {})]
    if len(tops) != 1:
        raise WordError(f"expected one design module, got {[n for n, _ in tops]}")
    name, mod = tops[0]
    return name, translate(mod)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netlist", help="word-level Yosys JSON (from synth_word.ys)")
    ap.add_argument("-o", "--out", type=Path, required=True)
    args = ap.parse_args(argv)
    name, mod = elaborate(args.netlist)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"creator": "atf-fit words.py",
                                    "modules": {name: mod}}, indent=1))
    n_sop = sum(1 for c in mod["cells"].values() if c["type"] == "$sop")
    print(f"{args.netlist} -> {args.out}  ({len(mod['cells'])} cells, {n_sop} $sop)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
