"""GAL20V8 / ATF20V8 device descriptor — simple + complex mode (24-pin sibling
of the GAL16V8).

Same OLMC architecture and mode scheme as the 16V8 — the fuse algorithm is shared
in devices/_galv8.py; this module only supplies the wider geometry. Every value
was reverse-engineered from GALasm 2.1 reference output (probes
build/rev/probe20{,b,fb}) and is validated bit-for-bit by --diff against GALasm.

Geometry
--------
- 24 pins. AND array 64 rows x 40 cols = 2560 fuses (20 input lines x 2).
- 8 OLMCs on pins 15..22. OLMC index i -> pin 22-i (pin 22 = OLMC 0, rows 0..7;
  pin 15 = OLMC 7, rows 56..63).
- Total 2706 fuses = 2560 array + 146 config.

Fuse map (matches GALasm/Lattice)
---------------------------------
- 0..2559     AND array (row-major: fuse = row*40 + col)
- 2560..2567  XOR[i]  (output polarity; 1 = active high), i = OLMC index
- 2568..2631  signature / UES (64 bits, cosmetic)
- 2632..2639  AC1[i]  (simple: 0=output, 1=dedicated input; complex: 1=active I/O)
- 2640..2703  PT product-term fuses (all 1)
- 2704        SYN (1 in simple/complex)
- 2705        AC0 (0=simple, 1=complex)

See _galv8.py for the shared simple/complex row layout and the array polarity
convention (a used literal clears its column to 0).
"""

from . import _galv8

NAME = "GAL20V8"
NUM_PINS = 24
GND_PIN = 12                               # standard DIP-24 supply corners; the
VCC_PIN = 24                               # logic-test vector marks them G and V
NUM_ROWS = 64
NUM_COLS = 40
ARRAY_SIZE = NUM_ROWS * NUM_COLS          # 2560
TOTAL_FUSES = 2706

FIRST_OLMC_PIN = 15
LAST_OLMC_PIN = 22
NUM_OLMCS = 8
ROWS_PER_OLMC = 8

XOR_BASE = 2560
SIG_BASE = 2568
SIG_BITS = 64
AC1_BASE = 2632
PT_BASE = 2640
SYN_FUSE = 2704
AC0_FUSE = 2705

# pin (1-based) -> base array column (true); complement at +1. None = not an
# array input line (GND/VCC, or an output-only OLMC pin with no feedback).
# Dedicated inputs and the 6 I/O feedback columns were reverse-engineered from
# GALasm probes probe20 / probe20b / probe20fb. Feedback pins 16..21 fold back on
# cols 30,26,22,18,14,10 (col = 10 + 4*(21-pin)); the end OLMC pins 15 and 22 are
# output-only (no feedback).
PIN_TO_COL = [
    2,      # pin 1  (CLK, usable as input)
    0,      # pin 2
    4,      # pin 3
    8,      # pin 4
    12,     # pin 5
    16,     # pin 6
    20,     # pin 7
    24,     # pin 8
    28,     # pin 9
    32,     # pin 10
    36,     # pin 11
    None,   # pin 12 = GND
    38,     # pin 13
    34,     # pin 14
    None,   # pin 15 = OLMC output-only (no feedback)
    30,     # pin 16 = I/O feedback
    26,     # pin 17 = I/O feedback
    22,     # pin 18 = I/O feedback
    18,     # pin 19 = I/O feedback
    14,     # pin 20 = I/O feedback
    10,     # pin 21 = I/O feedback
    None,   # pin 22 = OLMC output-only (no feedback)
    6,      # pin 23
    None,   # pin 24 = VCC
]

# OLMC output pins with no feedback into the array (output-only in complex mode).
NO_FEEDBACK_PINS = (15, 22)

# Registered mode: pin 1 is the global register clock, pin 13 the global /OE.
# Register feedback for OLMC i is at col REG_FB_COL0 + 4*i (RE'd from build/rev/
# r20ring): OLMC0->6 ... OLMC7->34. Cols 6/34 belong to inputs pin23/pin14 in the
# combinational modes, so those two pins are NOT array inputs in registered mode.
CLOCK_PIN = 1
OE_PIN = 13
REG_FB_COL0 = 6


# ---- device interface: delegate to the shared 16V8/20V8 core ----------------
def olmc_of_pin(pin):                     return _galv8.olmc_of_pin(_SELF, pin)
def column(pin, negated, mode="simple"):  return _galv8.column(_SELF, pin, negated, mode)
def pt_budget(i, mode="simple", registered=False):
    return _galv8.pt_budget(_SELF, i, mode, registered)
def finalize_config(fuses, mode="simple", driven=()):
    return _galv8.finalize_config(_SELF, fuses, mode, driven)
def config_regions():                     return _galv8.config_regions(_SELF)
def decode(fuses):                        return _galv8.decode(_SELF, fuses)
def encode_output(fuses, i, terms, inverted, oe_term=None, mode="simple", registered=False):
    return _galv8.encode_output(_SELF, fuses, i, terms, inverted, oe_term, mode, registered)

import sys as _sys
_SELF = _sys.modules[__name__]   # passed to _galv8 so it can read the constants above
