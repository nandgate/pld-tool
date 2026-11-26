"""GAL16V8 / ATF16V8C device descriptor — SIMPLE + COMPLEX mode fuse-map model.

Every value here was reverse-engineered from GALasm 2.1 reference output (see
synth/gal/build/rev/ probes) and is validated bit-for-bit by --diff against
GALasm.

Two combinational operation modes, chosen per design (see complex_mode flag
threaded from assemble.build_fuses):

- SIMPLE mode (SYN=1, AC0=0): all 8 product terms feed the OR gate, outputs
  always driven, no tri-state. AC1[i]=0 for an output, 1 for a dedicated input.
- COMPLEX mode (SYN=1, AC0=1): each active OLMC steals product-term row 0 for a
  tri-state output-enable (OE) term, leaving 7 for the OR plane. AC1[i]=1 for
  every active I/O (whether tri-state or always-on). Selected when ANY output
  carries a real OE (a Verilog `1'bz`); a chip-wide choice because SYN/AC0 are
  global, so one tri-state output drops every output to a 7-PT budget.

Complex-mode true-bidirectional feedback (reading an I/O pin back into the array
via pins 13-18; pins 12/19 have no feedback) is NOT yet wired — the SOP front
end is two-level over primary inputs only. Tri-state *outputs* are supported.

Geometry
--------
- 20 pins. AND array 64 rows x 32 cols = 2048 fuses.
- 8 OLMCs on pins 12..19. OLMC index i maps to pin 19-i (pin 19 = OLMC 0, rows
  0..7; pin 12 = OLMC 7, rows 56..63). PT budget = 8 (no dedicated OE row).
- Total 2194 fuses = 2048 array + config below.

Fuse map (matches GALasm/Lattice)
---------------------------------
- 0..2047     AND array (row-major: fuse = row*32 + col)
- 2048..2055  XOR[i]  (output polarity; 1 = active high), i = OLMC index
- 2056..2119  signature / UES (64 bits, cosmetic)
- 2120..2127  AC1[i]  (simple: 0 = output, 1 = dedicated input;
                       complex: 1 = active I/O, 0 = unused)
- 2128..2191  PT product-term fuses (all 1)
- 2192        SYN (1 in simple/complex mode)
- 2193        AC0 (0 = simple, 1 = complex)

OLMC row layout (rows 8*i .. 8*i+7 for OLMC i):
- SIMPLE:  all 8 rows are OR-plane product terms (budget 8).
- COMPLEX: row 8*i is the OE product term (all-1 = always enabled, else a single
           OE literal-set); rows 8*i+1..8*i+7 are the 7 OR-plane terms (budget 7).
  Confirmed bit-exact against GALasm probes build/rev/cplx{1,2} (mode 2).

Array polarity (as GALasm): a used literal clears its column to 0; an active
product-term row is all 1 except 0 at its connected literals. Unused rows stay
all 0 (a false term: it ANDs a pin with its complement -> 0, contributes nothing
to the OR). An empty term (row all 1) = constant-1.

Columns feed true literal at PIN_TO_COL[pin-1], complement at +1. The SOP front
end is two-level over primary inputs, so an output is never read back. An OLMC
pin can still BE a primary input: in simple mode with AC1=1, on the columns in
SIMPLE_OLMC_COL (a different map from complex mode's -- see there). Every OLMC
that is not an output is set AC1=1 in simple mode, so it is not driven.
"""

NAME = "GAL16V8"
NUM_PINS = 20
GND_PIN = 10                               # standard DIP-20 supply corners; the
VCC_PIN = 20                               # logic-test vector marks them G and V
NUM_ROWS = 64
NUM_COLS = 32
ARRAY_SIZE = NUM_ROWS * NUM_COLS          # 2048
TOTAL_FUSES = 2194

FIRST_OLMC_PIN = 12
LAST_OLMC_PIN = 19
NUM_OLMCS = 8

ROWS_PER_OLMC = 8                          # simple mode: all 8 are product terms

XOR_BASE = 2048
SIG_BASE = 2056
SIG_BITS = 64
AC1_BASE = 2120
PT_BASE = 2128                             # 64 product-term fuses, all 1
SYN_FUSE = 2192
AC0_FUSE = 2193

# pin (1-based) -> base array column (true); complement at +1. None = not an
# array input line (GND/VCC, or an output-only OLMC pin with no feedback).
#
# Complex-mode I/O feedback: pins 13..18 fold their pad back into the array on the
# 6 "gap" columns (6,10,14,18,22,26), interleaved with the dedicated inputs and
# running in REVERSE pin order (col = 6 + 4*(18-pin)). Reverse-engineered from
# GALasm probe build/rev/fb. Pins 12 and 19 are output-only -- no feedback path
# (GALasm: "mode 2: pins 12,19 can't be used as input") -- so they stay None.
PIN_TO_COL = [
    2,      # pin 1  (CLK, usable as input in simple mode)
    0,      # pin 2
    4,      # pin 3
    8,      # pin 4
    12,     # pin 5
    16,     # pin 6
    20,     # pin 7
    24,     # pin 8
    28,     # pin 9
    None,   # pin 10 = GND
    30,     # pin 11 (/OE, usable as input in simple mode)
    None,   # pin 12 = OLMC output-only (no feedback)
    26,     # pin 13 = I/O feedback
    22,     # pin 14 = I/O feedback
    18,     # pin 15 = I/O feedback
    14,     # pin 16 = I/O feedback
    10,     # pin 17 = I/O feedback
    6,      # pin 18 = I/O feedback
    None,   # pin 19 = OLMC output-only (no feedback)
    None,   # pin 20 = VCC
]

# OLMC output pins that have no feedback into the array (output-only in complex
# mode). Reading one back is a hard error -- a distinct message from GND/VCC.
NO_FEEDBACK_PINS = (12, 19)

# SIMPLE mode is different: an OLMC pin with AC1=1 is a dedicated input, and it
# does NOT arrive on the column complex mode gives it (PIN_TO_COL above). Read off
# WinCUPL fuse maps (SYN=1 AC0=0) and confirmed on an ATF16V8C:
#   pin 12 -> col 26
#   pin 13 -> col 22
#   pin 18 -> col 10
# Those are the only OLMC pins with evidence; any other is refused as a
# simple-mode input rather than guessed.
SIMPLE_OLMC_COL = {12: 26, 13: 22, 18: 10}
SIMPLE_OLMC_COL_SOURCE = "read from WinCUPL fuse maps and confirmed on an ATF16V8C"

# Registered mode: pin 1 is the global register clock, pin 11 the global /OE.
# Both stop being array inputs (freeing cols 2/30 for OLMC0/OLMC7 feedback).
# Register feedback for OLMC i is at col REG_FB_COL0 + 4*i (RE'd from build/rev/
# counter): OLMC0->2 ... OLMC7->30.
CLOCK_PIN = 1
OE_PIN = 11
REG_FB_COL0 = 2


# ---- device interface -------------------------------------------------------
# The 16V8 and 20V8 share one fuse algorithm; it lives in devices/_galv8.py,
# parameterised by this module's constants. See gal22v10.py for the interface
# contract. These thin wrappers are the whole difference between the two parts
# (constants + PIN_TO_COL above).
from . import _galv8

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
