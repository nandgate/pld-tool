"""ATF15xx device model over the vendored prjbureau ``database.json``.

The model is deliberately thin: the authoritative representation of a configured device is the **flat fuse array**
(length ``total_fuses``); the database supplies *named views* — product-term
crosspoints, per-macrocell option fields, UIM/GOE switch muxes, global and
config fields — layered over that array.

Field value convention (identical to prjbureau ``util/fusecli.py``): a field's
integer value is the **LSB-first** pack of its listed fuse bits, and
``values`` maps symbolic names to those integers.

Reality check baked in (see ``coverage()``): the database's named fields do *not*
cleanly partition the fuse space. On the ATF1504AS, with ``_DB_PATCHES``
applied, 392 fuses (chiefly unused macrocell-option bits) are named by no field,
and 192 fuses are *shared* by two fields (e.g. ``xor_a_mux``/``cas_mux``). The model treats those as documented
metadata, not errors — which is why the lossless guarantee comes from the flat
array + contiguous top-level ranges, not from the field set.
"""

import json
import os

__all__ = ["Device", "extract_field", "replace_field", "load_database",
           "PIN_ATTR_FIELD", "PIN_ATTR_NO_FUSE", "DEVICE_OPTION_FIELD",
           "DEVICE_OPTION_REFUSED", "DEVICE_OPTION_PACKER", "PD_PIN",
           "DEVICE_OPTION_DEFAULT"]

_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "database.json")


def load_database(path=_DB_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# -- database repair: the missing ATF1504AS MC46 fields ---------------------
#
# prjbureau's database.json describes 63 of the ATF1504AS's 64 macrocells with a
# 27-field record. MC46 (pad M46 = pin 25 on TQFP44) is the lone exception: its
# `oe_mux`, `o_mux`, `d_mux` and `dfast_mux` entries are simply absent — an
# upstream omission, not silicon. Without them pin 25, a general-purpose I/O, is
# undrivable.
#
# The fuse numbers below are RECONSTRUCTED from block C's perfectly regular
# layout (macrocells alternate ascending/descending within each pair):
#
#   d_mux    MC45=32441 MC47=32445  ->  MC46=32442  (mirrors MC34/36/.../44)
#   o_mux    MC45=32455 MC47=32451  ->  MC46=32452  (the pairing 55/52, 51/48)
#   oe_mux   MC45=[32600,32601,32614] MC47=[32604,32605,32610]
#                                 ->  MC46=[32602,32603,32613]
#
# Every one of those five fuses is claimed by no other field in the database
# (they sit in the "unmodeled" bucket coverage() reports), and `dfast_mux` aliases
# `o_mux` on one fuse exactly as it does on all 63 other macrocells.
# `test/test_mc46.py` is the gate.
#
# The `oe_mux` VALUE MAP goes by macrocell PARITY, not by block: every odd cell
# has `GOE2=2 GOE3=6 GOE4=1 GOE5=6`, every even cell has `GOE2=1 GOE3=5 GOE4=2
# GOE5=6` (`GND=0` and `VCC_pt5=7` in both). MC46 is even, so its values are
# DERIVED from an even sibling, not copied from its odd neighbours MC45/MC47:
# with the odd map, `GOE3` selects the even cell's `GOE5`, an undriven net. The
# fuse LIST is reconstructed, and matches the even-cell stride: MC44=32617,
# MC46=32613, MC48=32609.
_DB_PATCHES = {
    "ATF1504AS": {
        "macrocells": {
            "MC46": {
                "d_mux": {"fuses": [32442], "values": {"comb": 1, "fast": 0}},
                "o_mux": {"fuses": [32452], "values": {"comb": 1, "sync": 0}},
                "dfast_mux": {"fuses": [32452], "values": {"pad": 0, "pt2": 1}},
                # values filled in by `_apply_patches` from an even sibling
                "oe_mux": {"fuses": [32602, 32603, 32613], "values": None},
            },
        },
    },
}


def _sibling_values(part, section, entry, key):
    """The ``values`` map of ``key`` from a same-parity, same-block sibling.

    Raises rather than guessing: if the siblings disagree the parity rule this
    rests on is wrong, and a silent pick would reintroduce exactly the fault it
    exists to prevent.
    """
    n = int(entry[2:])
    blk = part[section][entry]["block"]
    maps = {}
    for other, spec in part[section].items():
        if other == entry or key not in spec:
            continue
        m = int(other[2:])
        if m % 2 == n % 2 and spec.get("block") == blk:
            maps[other] = tuple(sorted(spec[key]["values"].items()))
    if not maps:
        raise ValueError(f"{entry}.{key}: no same-parity sibling in block {blk} "
                         f"to derive the value map from")
    distinct = set(maps.values())
    if len(distinct) != 1:
        raise ValueError(f"{entry}.{key}: same-parity siblings in block {blk} "
                         f"disagree ({len(distinct)} different maps) -- the "
                         f"parity rule in model.py is wrong")
    return dict(next(iter(distinct)))


def _apply_patches(name, part):
    """Merge :data:`_DB_PATCHES` into a part, without overwriting the vendored
    data. Idempotent (re-applying our own patch to an already-patched dict is a
    no-op), but raises if upstream ever supplies a *different* value for a
    patched field — that means the patch must be reconciled or retired."""
    for section, entries in _DB_PATCHES.get(name, {}).items():
        for entry, fields in entries.items():
            target = part[section][entry]
            for key, val in fields.items():
                if isinstance(val, dict) and val.get("values") is None:
                    # DERIVED, not restated: the GOE encoding on this part goes by
                    # macrocell PARITY (see the note above), so take the value map
                    # from a sibling of the same parity in the same block. Copying
                    # the wrong-parity neighbour is the bug this replaces, and it
                    # cost a silicon run to find.
                    val = {**val, "values": _sibling_values(
                        part, section, entry, key)}
                if key in target and target[key] != val:
                    raise ValueError(
                        f"{name}.{section}.{entry}.{key} is now in the vendored "
                        f"database and disagrees with the reconstruction in "
                        f"model.py; reconcile then retire the patch "
                        f"({target[key]!r} vs {val!r})")
                target[key] = val
    return part


def extract_field(fuses, field):
    """Integer value of a named field = LSB-first pack of its fuse bits."""
    return sum(int(fuses[f]) << n for n, f in enumerate(field["fuses"]))


def replace_field(fuses, field, value):
    """Write ``value`` into a field's fuses (LSB-first). Mutates ``fuses``."""
    for n, f in enumerate(field["fuses"]):
        fuses[f] = (value >> n) & 1


def _iter_field_dicts(node):
    """Yield every ``{'fuses': [...], ...}`` leaf under a config/globals tree."""
    if isinstance(node, dict):
        if isinstance(node.get("fuses"), list):
            yield node
        else:
            for v in node.values():
                yield from _iter_field_dicts(v)


class Device:
    """One ATF15xx part from the database (e.g. ``ATF1504AS``)."""

    def __init__(self, name, db=None, package="TQFP44"):
        db = db or load_database()
        if name not in db:
            raise KeyError(f"{name!r} not in database (have {list(db)})")
        self.name = name
        self._d = _apply_patches(name, db[name])
        if package not in self._d["pins"]:
            raise KeyError(f"package {package!r} not on {name} "
                           f"(have {sorted(self._d['pins'])})")
        self.package = package
        # pad -> pin number (as a string, the database's own form). The ONE
        # place the package is read: everything downstream asks the device.
        self.pinmap = self._d["pins"][package]
        self.ranges = {k: tuple(v) for k, v in self._d["ranges"].items()}
        self.total_fuses = max(b for _, b in self.ranges.values())

    # -- named views -------------------------------------------------------

    def named_fields(self):
        """Yield ``(label, field_dict)`` for every named fuse field.

        Excludes product-term crosspoints (raw bits in the ``pterms`` range) and
        the raw ``user``/``reserved`` tails.
        """
        d = self._d
        for mc_name, mc in d["macrocells"].items():
            for key, val in mc.items():
                if isinstance(val, dict) and "fuses" in val:
                    yield f"mc.{mc_name}.{key}", val
        for sw_name, sw in d["switches"].items():
            yield f"sw.{sw_name}", sw["mux"]
        for g_name, g in d["globals"].items():
            for key, val in g.items():
                if isinstance(val, dict) and "fuses" in val:
                    yield f"glob.{g_name}.{key}", val
        for fld in _iter_field_dicts(d["config"]):
            yield "config", fld

    # -- lossless top-level slicing (the contiguous partition) -------------

    def slice_ranges(self, fuses):
        """Split the flat array into the DB's contiguous top-level ranges."""
        return {name: list(fuses[a:b]) for name, (a, b) in self.ranges.items()}

    def join_ranges(self, sliced):
        """Inverse of :meth:`slice_ranges` — reassemble the flat array."""
        out = [0] * self.total_fuses
        for name, (a, b) in self.ranges.items():
            out[a:b] = sliced[name]
        return out

    # -- semantic decode (for inspection / the eventual report) ------------

    def decode(self, fuses):
        """Structured decode of a configured device.

        Values are kept as raw integers (not symbolic names) so the decode is
        total — a bit pattern outside a field's ``values`` set still round-trips.
        Symbolic names are available via :meth:`value_name`.
        """
        out = {"macrocells": {}, "switches": {}, "globals": {}, "config": []}
        for label, field in self.named_fields():
            val = extract_field(fuses, field)
            kind = label.split(".", 1)[0]
            if kind == "mc":
                _, mc, key = label.split(".", 2)
                out["macrocells"].setdefault(mc, {})[key] = val
            elif kind == "sw":
                out["switches"][label.split(".", 1)[1]] = val
            elif kind == "glob":
                _, g, key = label.split(".", 2)
                out["globals"].setdefault(g, {})[key] = val
            else:
                out["config"].append(val)
        return out

    @staticmethod
    def value_name(field, value):
        """Symbolic name for a field value, or None if not enumerated."""
        for name, v in field.get("values", {}).items():
            if v == value:
                return name
        return None

    # -- coverage analysis (documented metadata, not a failure) ------------

    def coverage(self):
        """Return ``(covered, unmodeled, shared)``.

        ``covered``   : set of fuses named by some field or a raw range.
        ``unmodeled`` : fuses in no field and no raw range (sorted list).
        ``shared``    : {fuse: [labels...]} for fuses named by >1 field.
        """
        owner = {}
        shared = {}
        # raw ranges: every pterm crosspoint, plus the user/reserved tails.
        for name in ("pterms", "user", "reserved"):
            a, b = self.ranges[name]
            for f in range(a, b):
                owner.setdefault(f, name)
        for label, field in self.named_fields():
            for f in field["fuses"]:
                if f in owner and owner[f] not in ("pterms", "user", "reserved"):
                    shared.setdefault(f, [owner[f]]).append(label)
                owner[f] = label
        covered = set(owner)
        unmodeled = [f for f in range(self.total_fuses) if f not in covered]
        return covered, unmodeled, shared


# `.pins` attributes this flow can put in the fusemap, and the per-macrocell
# database field each one sets: one fuse each.
PIN_ATTR_FIELD = {
    "opencol":   ("output_driver", "open_drain"),
    "lowpower":  ("low_power", "on"),
    "slew=slow": ("slew_rate", "slow"),
}

# Attributes with NO fuse to set on a general I/O pin — refused, with the reason:
#   pullup   per-pin pull-up fuses exist only on TMS and TDI (`config/pins`).
#   schmitt  the database's only hysteresis field is `config/reset_hysteresis`,
#            which is GLOBAL and applies to the reset pin.
PIN_ATTR_NO_FUSE = {
    "pullup": "per-pin pull-up fuses exist only on TMS/TDI. Drive the pin instead",
    "schmitt": "there is no per-pin Schmitt fuse on this device -- the only "
               "hysteresis field is the global `reset_hysteresis`",
}


# `.pins` device options (`set <option> <value>`) this flow can put in the
# fusemap: option -> (config field, value when ON, value when OFF):
#
#   set keeper on -> fuse 34135, config/termination = bus_keeper
#   set pd1 on    -> fuse 34136, config/pd1_pin_func; pin 5 is reserved
#   set pd2 on    -> config/pd2_pin_func; pin 19 is reserved
#
# `PD_PIN` is what the reservation checks.
DEVICE_OPTION_FIELD = {
    "keeper": ("termination", "bus_keeper", "high_z"),
    "pd1":    ("pd1_pin_func", "pd", "user"),
    "pd2":    ("pd2_pin_func", "pd", "user"),
}

PD_PIN = {"pd1": 5, "pd2": 19}

# What a fusemap device option is when the `.pins` does not set it. Only the
# keeper is written either way, and it is ON by default (the erased state is
# off). A pad that nothing drives -- unused, or a released tri-state -- is weakly
# held at its last level instead of floating. Weakly: the TL866's pull resistors
# overpower it both ways, so a driver or a pull resistor always wins.
# `set keeper off` gives floating pads.
DEVICE_OPTION_DEFAULT = {"keeper": "on"}

# Options that reach the PACKER rather than the fusemap: they are decisions this
# fitter makes for itself, so the `.pins` gets to veto them. `on` is what the
# packer does anyway; `off` disables the named pass.
DEVICE_OPTION_PACKER = {"foldback", "xor"}

# Options with nothing to set, and why -- refused BY NAME rather than accepted
# and dropped, which is the whole point of parsing them at all.
DEVICE_OPTION_REFUSED = {
    ("tpd", None): "`tpd` is a timing target: it sets no fuse, and this "
                   "fitter has no timing model, so there is nothing here to "
                   "honour",
    ("jtag", "off"): "turning JTAG off would set `config/jtag_pin_func=user` "
                     "AND free TDI/TMS/TCK/TDO as I/O -- but this flow still "
                     "reserves those four pads, so today it would only cost "
                     "in-system programmability and gain nothing",
    ("optimize", "off"): "this fitter has no unoptimized mode -- cut selection, "
                         "factoring and cover minimization are not separable "
                         "passes here",
}
