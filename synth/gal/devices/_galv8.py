"""Shared fuse-map logic for the GAL16V8 / GAL20V8 family.

The 16V8 and 20V8 are the **same** OLMC architecture and mode scheme (SYN/AC0
global mode + per-OLMC XOR/AC1, 8 rows per OLMC) — they differ only in pin count
and array width. So the encode/decode/config algorithm lives here **once**,
parameterised by a thin descriptor module `d` that supplies the geometry
constants + PIN_TO_COL + NO_FEEDBACK_PINS + CLOCK_PIN + OE_PIN.

A descriptor `d` must expose: NUM_PINS, NUM_ROWS, NUM_COLS, ROWS_PER_OLMC,
NUM_OLMCS, FIRST_OLMC_PIN, LAST_OLMC_PIN, PIN_TO_COL, NO_FEEDBACK_PINS,
CLOCK_PIN, OE_PIN, XOR_BASE, SIG_BASE, AC1_BASE, PT_BASE, SYN_FUSE, AC0_FUSE,
TOTAL_FUSES.

Three operation modes (SYN,AC0), validated bit-for-bit vs GALasm for both parts:
- SIMPLE  (1,0): 8 OR-plane PTs per OLMC, always driven. AC1=0 output, 1 input.
- COMPLEX (1,1): row 8i = tri-state OE term, rows 8i+1..8i+7 = 7 OR terms; AC1=1
  per active I/O. I/O pins fold their pad back on col 2+4*olmc; end OLMC pins
  (NO_FEEDBACK_PINS) are output-only.
- REGISTERED (0,1): a chip with any D-flip-flop. Per macrocell, AC1 picks
  registered (0) vs combinational (1). A REGISTERED output uses all 8 rows for
  the D-input sum (no OE row — output-enable is the global /OE pin) and feeds Q
  back into the array. A COMBINATIONAL output in a registered chip is encoded
  exactly like complex (OE row + 7). Pin 1 -> clock and OE_PIN -> /OE stop being
  array inputs, which frees their columns so ALL 8 OLMCs get a feedback column
  (col 2+4*olmc); reverse-engineered from GALasm probes build/rev/reg*,counter.

The design mode is chosen by assemble.build_fuses: registered if any output is a
flop, else complex if any output has a real OE, else simple.
"""


def olmc_of_pin(d, pin):
    """OLMC index for an output pin, or None. OLMC 0 = the highest OLMC pin."""
    if d.FIRST_OLMC_PIN <= pin <= d.LAST_OLMC_PIN:
        return d.LAST_OLMC_PIN - pin
    return None


def _reg_fb_cols(d):
    """The 8 register-feedback array columns (one per OLMC) in registered mode."""
    return {d.REG_FB_COL0 + 4 * i for i in range(d.NUM_OLMCS)}


def _true_col(d, pin, mode):
    """Base (true-literal) array column for `pin` in `mode`, or None if the pin is
    not an array input there. Complement literal is at +1."""
    if mode == "registered":
        if pin == d.CLOCK_PIN or pin == d.OE_PIN:
            return None                          # reserved: clock / global /OE
        olmc = olmc_of_pin(d, pin)
        if olmc is not None:
            return d.REG_FB_COL0 + 4 * olmc      # register feedback column
        base = d.PIN_TO_COL[pin - 1]             # dedicated input
        if base is None or base in _reg_fb_cols(d):
            # a dedicated input whose column is reused by a register-feedback line
            # is not available as an array input in registered mode
            return None
        return base
    if mode == "simple" and olmc_of_pin(d, pin) is not None:
        # an OLMC pin read as an input in simple mode has its own column map,
        # known only where there is evidence (SIMPLE_OLMC_COL in the descriptor)
        return getattr(d, "SIMPLE_OLMC_COL", {}).get(pin)
    return d.PIN_TO_COL[pin - 1]                 # simple / complex


def column(d, pin, negated, mode):
    """Array column for a literal on `pin` (true, or complement at +1)."""
    base = _true_col(d, pin, mode)
    if base is None:
        if mode == "registered" and pin in (d.CLOCK_PIN, d.OE_PIN):
            what = "clock" if pin == d.CLOCK_PIN else "global /OE"
            raise ValueError(f"pin {pin} is the {what} in registered mode on the "
                             f"{d.NAME}, not an array input")
        if mode == "simple" and olmc_of_pin(d, pin) is not None:
            known = sorted(getattr(d, "SIMPLE_OLMC_COL", {}))
            src = getattr(d, "SIMPLE_OLMC_COL_SOURCE", "")
            raise ValueError(f"pin {pin} as an input in simple mode on the {d.NAME} "
                             f"is not established: its array column is known "
                             f"only for pins {known or 'none'}"
                             + (f" ({src})" if src else "")
                             + ". It needs a bench measurement first.")
        if pin in d.NO_FEEDBACK_PINS:
            raise ValueError(f"pin {pin} is an output-only OLMC with no feedback "
                             f"on the {d.NAME}; it cannot be read back into the "
                             f"array (use a feedback-capable I/O pin for a bus)")
        raise ValueError(f"pin {pin} is not an array input on the {d.NAME} (GND/VCC)")
    return base + (1 if negated else 0)


def _has_oe_row(mode, registered):
    """A macrocell steals row 0 for the tri-state OE term unless it is simple-mode
    or a registered flop (whose enable is the global /OE pin)."""
    return mode != "simple" and not registered


def pt_budget(d, i, mode="simple", registered=False):
    """OR/D-plane product-term budget of OLMC i: 8, or 7 when an OE row is stolen."""
    return d.ROWS_PER_OLMC - (1 if _has_oe_row(mode, registered) else 0)


def _set_row_ones(d, fuses, row):
    base = row * d.NUM_COLS
    for c in range(d.NUM_COLS):
        fuses[base + c] = 1


def _write_row(d, fuses, row, term, mode):
    """Set one array row all-1s, then clear (0) each connected literal's column.
    term None or [] -> row stays all-1s (const-true / always-enabled term)."""
    _set_row_ones(d, fuses, row)
    for lit_pin, neg in (term or []):
        fuses[row * d.NUM_COLS + column(d, lit_pin, neg, mode)] = 0


def encode_output(d, fuses, i, terms, inverted, oe_term=None, mode="simple",
                  registered=False):
    """Write OLMC i's array rows + config bits for one output.

    registered flop : all 8 rows are D-input product terms (no OE), AC1=0.
    OE-row layout   : row 8i = OE term, rows 8i+1.. = OR terms (complex, and a
                      combinational output inside a registered chip), AC1=1.
    simple output   : rows 8i.. are the OR terms, AC1=0."""
    start = i * d.ROWS_PER_OLMC
    if _has_oe_row(mode, registered):
        _write_row(d, fuses, start, oe_term, mode)          # OE product term
        for k, term in enumerate(terms):
            _write_row(d, fuses, start + 1 + k, term, mode)
    else:
        assert oe_term is None, "no OE row in this mode"
        for k, term in enumerate(terms):
            _write_row(d, fuses, start + k, term, mode)
    # AC1: simple output=0; complex/comb-in-registered active I/O=1; reg flop=0.
    if mode == "simple":
        fuses[d.AC1_BASE + i] = 0
    else:
        fuses[d.AC1_BASE + i] = 0 if registered else 1
    fuses[d.XOR_BASE + i] = 0 if inverted else 1           # output polarity


def finalize_config(d, fuses, mode="simple", driven=()):
    """Global mode bits (SYN,AC0), set once after all outputs. Every OLMC not in
    `driven` (the design's outputs) must not drive its pin:
      simple mode      AC1=0 is an output that is ALWAYS driven; AC1=1 makes it a
                       dedicated input.
      registered mode  AC1=0 is a registered output, driven whenever the /OE pin
                       is low; AC1=1 makes it combinational, enabled by its own
                       OE row, which is all 0 here: never driven. AC1=1 is also
                       what makes its feedback column carry the PIN rather than
                       a flip-flop, for an OLMC pin read as an input.
      complex mode     AC1=0 takes its output enable from the /OE pin (pin 11 on
                       the 16V8, 13 on the 20V8), so it drives whenever that pin
                       is low (measured on a GAL20V8B); AC1=1 uses its own OE
                       row, all 0 here: never driven.
    A pin the design does not drive must not fight whatever the board connects
    to it. (GALasm leaves these cells at AC1=0.)"""
    fuses[d.SYN_FUSE] = 0 if mode == "registered" else 1
    fuses[d.AC0_FUSE] = 0 if mode == "simple" else 1
    for i in range(d.NUM_OLMCS):
        if i not in driven:
            fuses[d.AC1_BASE + i] = 1
    for f in range(d.PT_BASE, d.PT_BASE + d.NUM_ROWS):     # product-term fuses on
        fuses[f] = 1


def config_regions(d):
    """(start, end) fuse spans emitted as *L lines after the array, matching
    GALasm's grouping: XOR, UES, AC1, PT, SYN, AC0."""
    return [(d.XOR_BASE, d.SIG_BASE), (d.SIG_BASE, d.AC1_BASE),
            (d.AC1_BASE, d.PT_BASE), (d.PT_BASE, d.SYN_FUSE),
            (d.SYN_FUSE, d.AC0_FUSE), (d.AC0_FUSE, d.TOTAL_FUSES)]


# ---- fuse-map decode (function per output, for verify.py) --------------------

_CONST0 = object()   # a product term that ANDs a pin with its own complement -> 0


def _row(d, fuses, r):
    base = r * d.NUM_COLS
    return fuses[base:base + d.NUM_COLS]


def mode_of(d, fuses):
    """(SYN,AC0) -> 'simple' / 'complex' / 'registered'."""
    syn, ac0 = fuses[d.SYN_FUSE], fuses[d.AC0_FUSE]
    if syn == 1 and ac0 == 0:
        return "simple"
    if syn == 1 and ac0 == 1:
        return "complex"
    return "registered"                          # syn=0, ac0=1


def _row_literals(d, row, mode):
    """Decode one array row -> list of (pin, negated), or _CONST0. Empty list =
    constant-1 term (all fuses intact)."""
    lits = []
    for pin in range(1, d.NUM_PINS + 1):
        base = _true_col(d, pin, mode)
        if base is None:
            continue
        true_on = row[base] == 0          # cleared fuse = literal connected
        comp_on = row[base + 1] == 0
        if true_on and comp_on:
            return _CONST0
        if true_on:
            lits.append((pin, False))
        if comp_on:
            lits.append((pin, True))
    return lits


def _collect_terms(d, rows, mode):
    """OR/D-plane rows -> product-term list (dropping false/const-0 rows)."""
    terms = []
    for row in rows:
        if not any(row):                        # all-0 -> false term
            continue
        lits = _row_literals(d, row, mode)
        if lits is _CONST0:
            continue
        terms.append(lits)
    return terms


def decode(d, fuses):
    """{output_pin: (terms, active_high)} for driven outputs. Reads the mode from
    (SYN,AC0); AC1 per macrocell picks the row layout. For a registered output the
    `terms` are its D (next-state) function — the verifier treats fed-back Q pins
    as free variables, so functional equivalence holds without temporal analysis.
    The complex/comb OE row (offset 0) is not modelled (bit-exact diff covers it)."""
    mode = mode_of(d, fuses)
    if mode in ("registered", "complex"):
        # A rowless OLMC at AC1=0 is not an input: in registered mode its feedback
        # column carries its flip-flop, and in either mode it drives its pin
        # whenever the /OE pin is low. One whose pin is read anyway is refused
        # rather than decoded as the pin (see finalize_config).
        read = set()
        for r in range(d.NUM_ROWS):
            row = _row(d, fuses, r)
            if any(row):
                lits = _row_literals(d, row, mode)
                if lits is not _CONST0:
                    read |= {p for p, _ in lits}
        for i in range(d.NUM_OLMCS):
            pin = d.LAST_OLMC_PIN - i
            rows = [_row(d, fuses, i * d.ROWS_PER_OLMC + r) for r in range(d.ROWS_PER_OLMC)]
            if fuses[d.AC1_BASE + i] == 0 and not any(any(r) for r in rows) and pin in read:
                why = ("the array reads that cell's flip-flop, not the pin"
                       if mode == "registered" else
                       f"the cell drives the pin whenever pin {d.OE_PIN} is low")
                raise ValueError(f"pin {pin} is read as an input, but its cell (OLMC {i}) "
                                 f"is left at AC1=0 in {mode} mode: {why}")
    outs = {}
    for i in range(d.NUM_OLMCS):
        pin = d.LAST_OLMC_PIN - i
        active_high = fuses[d.XOR_BASE + i] == 1
        ac1 = fuses[d.AC1_BASE + i]
        start = i * d.ROWS_PER_OLMC
        if mode == "simple":
            if ac1 == 1:                          # dedicated input, not an output
                continue
            rows = [_row(d, fuses, start + r) for r in range(d.ROWS_PER_OLMC)]
            if not (active_high or any(any(r) for r in rows)):
                continue                          # unused NC pin
        elif mode == "complex":
            if ac1 != 1:                          # AC1=1 marks an active I/O
                continue
            if not any(_row(d, fuses, start)):    # OE row all 0: never enabled, so
                continue                          # an input or unused, not an output
            rows = [_row(d, fuses, start + 1 + r) for r in range(d.ROWS_PER_OLMC - 1)]
        else:                                     # registered
            registered = ac1 == 0
            if registered:
                rows = [_row(d, fuses, start + r) for r in range(d.ROWS_PER_OLMC)]
            else:
                rows = [_row(d, fuses, start + 1 + r) for r in range(d.ROWS_PER_OLMC - 1)]
            if not (active_high or any(any(r) for r in rows)):
                continue                          # unused macrocell
        outs[pin] = (_collect_terms(d, rows, mode), active_high)
    return outs
