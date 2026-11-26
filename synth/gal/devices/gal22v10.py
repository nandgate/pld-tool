"""GAL22V10 / ATF22V10C device descriptor — fuse-map model.

Every value here was sourced from galette
(github.com/simon-frankau/galette: src/chips.rs, gal.rs, gal_builder.rs,
writer.rs) and then CONFIRMED bit-for-bit against GALasm 2.1 reference `.jed`
output (see synth/gal/oracle/). Do NOT edit from memory — re-validate against the
oracle (`oracle/build_oracle.sh`) if you change anything.

Geometry
--------
- 24 pins, AND array of NUM_ROWS x NUM_COLS = 132 x 44 = 5808 fuses.
- 10 output logic macrocells (OLMC) on pins 14..23.
- Total fuses 5892 = 5808 array + 20 config (xor/ac1) + 64 signature.

Array (fuses 0..5807, row-major: fuse = row*44 + col)
-----------------------------------------------------
- OLMC i (i=0..9) owns rows OLMC_START_ROW[i] .. +OLMC_SIZE[i]-1.
  Within a block: row_offset 0 = OE / tri-state term; row_offset 1..size-1 =
  the OR-plane sum-of-products rows. So PT budget = OLMC_SIZE[i] - 1.
- Row 0 = global async-reset (AR) product term; row 131 = global sync-preset
  (SP). Both all-zero (unused) for a combinational design.
- Pin i (1-based) feeds two adjacent columns: true literal at PIN_TO_COL[pin-1],
  complement at +1.

Fuse polarity (matches GALasm/galette exactly)
----------------------------------------------
- A *used* literal clears its column to 0; everything else in an active term row
  is 1. So an active product-term row = all 1 except 0 at its connected literals.
- An always-enabled (combinational) OE row = all 1 (the "true"/empty term).
- Unused rows (tail OR rows, unused OLMCs, AR/SP) = all 0.

Config (fuses 5808..5827): interleave(xor[0..9], ac1[0..9])
-----------------------------------------------------------
- position 2k = xor[k] (S0: 1 = active high), 2k+1 = ac1[k] (S1: 1 = combinational,
  registered = !ac1).
- The config index for OLMC i is REVERSED: ci = NUM_OLMCS-1-i (see config_index).

Signature (fuses 5828..5891): 64 bits, cosmetic (device label / UES).
"""

NAME = "GAL22V10"
NUM_PINS = 24
GND_PIN = 12                               # standard DIP-24 supply corners; the
VCC_PIN = 24                               # logic-test vector marks them G and V

# There is deliberately NO power-on-state constant here. A datasheet POR is
# conditional (Vcc ramp rate) and a programmer socket does not promise those
# conditions, so a power-up value is not a device fact. logicic.py derives a
# known state by asserting the design's own async reset, and emits X when it
# cannot.
NUM_ROWS = 132
NUM_COLS = 44
ARRAY_SIZE = NUM_ROWS * NUM_COLS          # 5808
TOTAL_FUSES = 5892

FIRST_OLMC_PIN = 14
LAST_OLMC_PIN = 23
NUM_OLMCS = 10

# Dedicated register clock (also usable as an ordinary array input on this part,
# unlike the 16V8/20V8 where registered mode reclaims pin 1). assemble.py reads
# CLOCK_PIN to check every registered output shares the one global clock.
CLOCK_PIN = 1

# A registered OLMC feeds its register COMPLEMENT (/Q) back into the array (the
# 22V10's feedback mux selects /Q, not Q). assemble.py flips the column of any
# literal that reads a registered pin so it still denotes the logical Q; decode
# undoes the flip. The 16V8/20V8 feed back true Q on a dedicated column and leave
# this unset.
REGISTERED_FEEDBACK_INVERTED = True

# Every OLMC keeps its OE product-term row even when registered, so a registered
# output can drive the pad through a per-pin tri-state enable (Q.R + Q.E). The
# 16V8/20V8 registered macrocell instead shares the one global /OE pin and leaves
# this unset -- assemble.py rejects a per-pin OE on a registered V8 output.
REGISTERED_PER_PIN_OE = True

# rows per OLMC block (includes the 1 OE row); PT budget = size - 1
OLMC_SIZE = [9, 11, 13, 15, 17, 17, 15, 13, 11, 9]          # PT: 8,10,12,14,16,16,14,12,10,8
OLMC_START_ROW = [122, 111, 98, 83, 66, 49, 34, 21, 10, 1]

AR_ROW = 0
SP_ROW = 131

# pin (1-based) -> base array column; None = GND/VCC (not an array input)
PIN_TO_COL = [
    0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, None,    # pins  1..12 (12 = GND)
    42, 38, 34, 30, 26, 22, 18, 14, 10, 6, 2, None,   # pins 13..24 (24 = VCC)
]

CONFIG_BASE = 5808     # interleave(xor, ac1), 20 bits
SIG_BASE = 5828
SIG_BITS = 64


def olmc_of_pin(pin):
    """OLMC index (0..9) for an output pin, or None if pin is not an OLMC pin."""
    if FIRST_OLMC_PIN <= pin <= LAST_OLMC_PIN:
        return pin - FIRST_OLMC_PIN
    return None


def config_index(olmc_i):
    """xor/ac1 array index for OLMC i — REVERSED relative to the array rows."""
    return NUM_OLMCS - 1 - olmc_i


def column(pin, negated):
    """Array column for a literal on `pin` (true or complement)."""
    base = PIN_TO_COL[pin - 1]
    if base is None:
        raise ValueError(f"pin {pin} is GND/VCC, not an array input")
    return base + (1 if negated else 0)


# ---- device interface -------------------------------------------------------
# assemble.py / verify.py drive a device through the methods below, so device
# families with different fuse layouts (e.g. the GAL16V8's global mode bits) live
# entirely here. A descriptor must provide: the geometry constants above plus
# olmc_of_pin, column, pt_budget, encode_output, finalize_config, config_regions,
# and decode. Everything the 22V10 needs is self-contained in this module.

def pt_budget(i, mode="simple", registered=False):
    """Product-term budget of OLMC i (its OR-plane rows; excludes the OE row).
    The 22V10 has no global mode, so mode/registered are ignored."""
    return OLMC_SIZE[i] - 1


def _set_row_ones(fuses, row):
    base = row * NUM_COLS
    for c in range(NUM_COLS):
        fuses[base + c] = 1


def _write_row(fuses, row, term):
    """Set one array row: all 1s, then clear (0) each connected literal's column.
    term None or [] -> row stays all 1s (a const-true / always-enabled term)."""
    _set_row_ones(fuses, row)
    for lit_pin, neg in (term or []):
        fuses[row * NUM_COLS + column(lit_pin, neg)] = 0


def encode_output(fuses, i, terms, inverted, oe_term=None, mode="simple",
                  registered=False):
    """Write OLMC i's array rows + config bits for one output.
    `terms` is a list of product terms, each a list of (pin, negated). The 22V10
    always has a per-OLMC OE row: `oe_term` (a single product term) drives the
    tri-state, or None = all-1s = always enabled. `mode` is ignored (no global
    mode on this part). `registered` picks the OLMC's S1 (ac1) bit: a registered
    output clocks its OR-plane sum through the flop (ac1=0); a combinational
    output feeds the array through directly (ac1=1). The row layout (OE row +
    OR rows) and PT budget are identical either way — only ac1 differs. A
    registered output is always output-enabled (its OE row stays all-1s); the
    global clock is CLOCK_PIN and the flop's Q feeds back on its own pin."""
    start = OLMC_START_ROW[i]
    _write_row(fuses, start, oe_term)                    # OE row
    for k, term in enumerate(terms):
        _write_row(fuses, start + 1 + k, term)
    ci = config_index(i)
    fuses[CONFIG_BASE + 2 * ci] = 0 if inverted else 1   # xor (S0): active high
    fuses[CONFIG_BASE + 2 * ci + 1] = 0 if registered else 1  # ac1 (S1): 0=reg


def encode_ar(fuses, term):
    """Write the global async-reset product term (row 0), shared by every
    registered macrocell. `term` = a single product term [(pin, negated), ...];
    AR fires (async-clears all registered flops to 0) when the term is true,
    active-high. Presence of this function is how assemble.py detects that the
    part has a global AR term at all."""
    if term:
        _write_row(fuses, AR_ROW, term)


def encode_sp(fuses, term):
    """Write the global sync-preset product term (row 131), the clocked mirror of
    AR: shared by every registered macrocell, `term` = a single product term; on
    the clock edge SP sets all registered flops to 1 when the term is true,
    active-high. Presence of this function is how assemble.py detects the part has
    a global SP term."""
    if term:
        _write_row(fuses, SP_ROW, term)


def finalize_config(fuses, mode="simple", driven=()):
    """Set once after all outputs. The 22V10 has no global mode bits, and an OLMC
    no output was written to already has an all-0 OE row: never driven.

    But S1 (ac1) also picks what a cell feeds back into the array: its PIN when
    combinational (1), its flip-flop's /Q when registered (0). So an OLMC pin the
    design reads as an INPUT needs S1=1, or the array reads a flip-flop nothing
    uses instead of the pin. Unused cells keep S1=0, as GALasm writes them."""
    for i in range(NUM_OLMCS):
        if i not in driven and _pin_read(fuses, FIRST_OLMC_PIN + i):
            fuses[CONFIG_BASE + 2 * config_index(i) + 1] = 1


def config_regions():
    """(start, end) fuse spans emitted as *L lines after the array: the
    interleaved xor/ac1 config, then the signature/UES."""
    return [(CONFIG_BASE, SIG_BASE), (SIG_BASE, TOTAL_FUSES)]


# ---- fuse-map decode (function per output, for verify.py) --------------------

_CONST0 = object()   # a product term that ANDs a pin with its own complement -> 0


def _row(fuses, r):
    base = r * NUM_COLS
    return fuses[base:base + NUM_COLS]


def _pin_read(fuses, pin):
    """Does any product term in use (a row not all 0) connect either column of
    `pin`?"""
    t = PIN_TO_COL[pin - 1]
    return any(any(row) and (row[t] == 0 or row[t + 1] == 0)
               for row in (_row(fuses, r) for r in range(NUM_ROWS)))


def _row_literals(row):
    """Decode one array row -> list of (pin, negated), or _CONST0 if it ANDs a
    pin with its own complement. Empty list = constant-1 term (all fuses intact)."""
    lits = []
    for pin in range(1, NUM_PINS + 1):
        base = PIN_TO_COL[pin - 1]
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


def decode(fuses):
    """{output_pin: (terms, active_high)} for driven outputs. `terms` = list of
    [(pin, negated), ...]. A registered output (ac1=0) has the SAME row layout as
    a combinational one (OE row + OR rows), so its OR plane decodes to the flop's
    D (next-state) function; verify.py treats the fed-back Q pins as free
    variables, so functional equivalence holds without temporal analysis (the AR
    row 0 / SP row 131 are not modelled here — covered by the bit-exact diff)."""
    # Registered pins feed back /flop (see REGISTERED_FEEDBACK_INVERTED): a literal
    # decoded on such a pin is column-flipped back to the logical Q so the
    # returned function is in the same polarity as the RTL (what verify.py needs).
    # The tap is BEFORE the S0 XOR, so an ACTIVE-LOW registered OLMC (xor=0) holds
    # the complement in its flop and feeds the logical value back un-inverted --
    # no flip. Mirrors the same rule in assemble.build_fuses.
    reg_pins = {FIRST_OLMC_PIN + i for i in range(NUM_OLMCS)
                if fuses[CONFIG_BASE + 2 * config_index(i) + 1] == 0
                and fuses[CONFIG_BASE + 2 * config_index(i)] == 1
                and any(_row(fuses, OLMC_START_ROW[i]))}
    # A pin read as an input whose cell never drives it (OE row all 0) must be
    # combinational (S1=1), or the array reads the cell's flip-flop, not the pin
    # (see finalize_config). Refuse it rather than decode it as the pin.
    for i in range(NUM_OLMCS):
        pin = FIRST_OLMC_PIN + i
        if (not any(_row(fuses, OLMC_START_ROW[i]))
                and fuses[CONFIG_BASE + 2 * config_index(i) + 1] == 0
                and _pin_read(fuses, pin)):
            raise ValueError(f"pin {pin} is read as an input, but its cell (OLMC {i}) "
                             f"is set registered (S1=0): the array reads that cell's "
                             f"flip-flop, not the pin")
    outs = {}
    for i in range(NUM_OLMCS):
        pin = FIRST_OLMC_PIN + i
        ci = config_index(i)
        active_high = fuses[CONFIG_BASE + 2 * ci] == 1
        start = OLMC_START_ROW[i]
        size = OLMC_SIZE[i]
        if not any(_row(fuses, start)):       # OE row all-0 -> undriven/unused
            continue
        terms = []
        for r in range(start + 1, start + size):
            row = _row(fuses, r)
            if not any(row):                  # all-0 -> false term, contributes nothing
                continue
            lits = _row_literals(row)
            if lits is _CONST0:
                continue
            terms.append([(p, n ^ (p in reg_pins)) for p, n in lits])
        outs[pin] = (terms, active_high)
    return outs
