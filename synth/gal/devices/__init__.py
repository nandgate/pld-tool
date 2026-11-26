"""Device registry for the synth/gal PLD flow.

Each descriptor module (e.g. gal22v10) provides a common interface consumed by
assemble.py and verify.py -- geometry constants plus olmc_of_pin, column,
pt_budget, encode_output, finalize_config, config_regions, and decode -- so a
new device family is added by dropping in a module and registering it here.

Device names map to their descriptor module. ATF parts are fuse-map-compatible
clones of the Lattice GALs, so they alias to the same descriptor; the requested
name is still what gets stamped in the JED note (see assemble.emit_jed).
"""

from . import gal22v10
from . import gal16v8
from . import gal20v8

# The suffix zoo is speed / power / temperature grading only -- L and Q are
# low-power and quarter-power, Z is zero-power, EXT is extended temperature -- and
# none of it moves a fuse, so every graded part number of a family maps to the
# family's one fuse-map model. These are the PARTS' names; which programmer writes
# a part (and what it calls it) is the programming step's business, not this file's.
_REGISTRY = {
    "GAL22V10":    gal22v10,
    "GAL22V10B":   gal22v10,
    "GAL22V10C":   gal22v10,
    "GAL22V10D":   gal22v10,
    "ATF22V10":    gal22v10,
    "ATF22V10B":   gal22v10,
    "ATF22V10BL":  gal22v10,
    "ATF22V10BQ":  gal22v10,
    "ATF22V10BQL": gal22v10,
    "ATF22V10C":   gal22v10,
    "ATF22V10CZ":  gal22v10,
    "ATF22V10CQ":  gal22v10,
    "ATF22V10CQZ": gal22v10,
    "ATF22V10CEXT": gal22v10,
    "GAL16V8":     gal16v8,
    "GAL16V8A":    gal16v8,
    "GAL16V8B":    gal16v8,
    "GAL16V8C":    gal16v8,
    "GAL16V8D":    gal16v8,
    "ATF16V8":     gal16v8,
    "ATF16V8B":    gal16v8,
    "ATF16V8BL":   gal16v8,
    "ATF16V8BQ":   gal16v8,
    "ATF16V8BQL":  gal16v8,
    "ATF16V8C":    gal16v8,
    "ATF16V8CZ":   gal16v8,
    "ATF16V8CEXT": gal16v8,
    "GAL20V8":     gal20v8,
    "GAL20V8A":    gal20v8,
    "GAL20V8B":    gal20v8,
    "GAL20V8C":    gal20v8,
    "GAL20V8D":    gal20v8,
    "ATF20V8":     gal20v8,
    "ATF20V8B":    gal20v8,
    "ATF20V8BL":   gal20v8,
    "ATF20V8BQ":   gal20v8,
    "ATF20V8BQL":  gal20v8,
}


def get(name):
    """Resolve a device name (case-insensitive) to its descriptor module."""
    dev = _REGISTRY.get(name.upper())
    if dev is None:
        raise SystemExit(f"unknown device {name!r}; known: "
                         f"{', '.join(sorted(_REGISTRY))}")
    return dev
