#!/usr/bin/env python3
"""pinspec.py - validate a project's <top>.pins against the device, and emit
the one artifact the RTL consumes.

The .pins file is the single source of truth for a project's pin assignment
AND pin attributes. Device/package are toolchain constants passed in by the
Makefile; the device's physical pin map (legal pins, JTAG pins, global
clock/clear/OE/power-down pins) is read from prjbureau's database.json so it is
never duplicated here.

Output (into --outdir):
  <top>.pinspec.vh   generated Verilog `define's (role counts) so the RTL can
                     size itself from the spec with no hand-copied constant.

.pins line forms -- PARSED BY `pinsfile.py`, whose docstring is the reference for
the file format itself (including the `board <name>` directive). What this file
owns is the attribute and option vocabulary below and the device-database
validation:

  <signal>  <pin|auto>  <role>  [attr ...]      a pin
  set <option> <value>                          a device-global option
  board <name>                                  pins are in that board's numbers

  role  (REQUIRED): in | out | io | clk | clr | test
  attr  (opt-in)  : pullup | opencol | schmitt | lowpower | slew=slow
  set option      : pd1 on|off | pd2 on|off | security on|off | tpd <n> | jtag on|off
                    xor on|off | foldback on|off | optimize on|off | keeper on|off

A .pins file may contain only 'set' lines (no pin rows): the pins are then
auto-assigned by the fitter, but the project's options still live in one place.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pinsfile                                              # noqa: E402

# Not a second copy: `pinsfile` is the one parser and the one role list.
ROLES = set(pinsfile.ROLES)

# opt-in per-pin attributes (all default off). Which of them the device can
# honour is the fitter's call: it writes opencol/lowpower and refuses
# pullup/schmitt by name (the part has no fuse for either).
ATTRS = {"pullup", "opencol", "schmitt", "lowpower"}

# device-global options settable with 'set'. on/off options validate their
# value; 'tpd' takes a number.
ONOFF_OPTIONS = {"pd1", "pd2", "security", "jtag", "xor", "foldback", "optimize",
                 "keeper"}
SET_OPTIONS = ONOFF_OPTIONS | {"tpd"}


def die(msg, lineno=None):
    where = f" (line {lineno})" if lineno else ""
    sys.exit(f"pinspec: error{where}: {msg}")


def load_device(db_path, device, package):
    with open(db_path) as f:
        db = json.load(f)
    if device not in db:
        die(f"device {device} not in {db_path}")
    dev = db[device]
    if package not in dev["pins"]:
        die(f"package {package} not available on {device}")
    pad_to_pin = {pad: int(pin) for pad, pin in dev["pins"][package].items()}

    def special(*funcs):
        out = set()
        for fn in funcs:
            pad = dev["specials"].get(fn)
            if pad in pad_to_pin:
                out.add(pad_to_pin[pad])
        return out

    return {
        "all_pins": set(pad_to_pin.values()),
        "jtag":     special("TDI", "TMS", "TCK", "TDO"),
        "clk":      special("CLK1", "CLK2", "CLK3"),
        "clr":      special("CLR"),
        "pd1":      special("PD1"),
        "pd2":      special("PD2"),
    }


def parse(path):
    """Return (pins, options). pins: list of dicts; options: dict.

    The file itself is read by `pinsfile`, the one `.pins` parser, shared with
    atf-fit and `logicic.py`. What stays here is the attribute and option
    vocabularies and the device-database validation below. `pin` is `"auto"` or an int TQFP pin, whatever numbering
    the file was written in.
    """
    try:
        spec = pinsfile.load(path)
    except pinsfile.PinsError as e:
        sys.exit(f"pinspec: error: {e}")

    for opt in spec.options:
        if opt not in SET_OPTIONS:
            die(f"unknown option '{opt}'")

    pins = []
    for r in spec.rows:
        for a in r.attrs:
            if a.split("=", 1)[0] not in ATTRS | {"slew"}:
                die(f"unknown attribute '{a}'", r.lineno)
        pins.append({"signal": r.signal, "pin": "auto" if r.pin is None else r.pin,
                     "role": r.role, "attrs": list(r.attrs), "lineno": r.lineno,
                     "token": r.token})
    return pins, dict(spec.options)


def validate(pins, options, dev):
    legal = dev["all_pins"] - dev["jtag"]
    seen_pins, placed_pins, seen_sig = {}, {}, set()
    for p in pins:
        sig, pin, role, ln = p["signal"], p["pin"], p["role"], p["lineno"]
        if role == "test" and p["attrs"]:
            die(f"'{sig}' is a `test` row, which the fitter never sees, so pin "
                f"attributes ({', '.join(p['attrs'])}) on it would be silently "
                f"dropped", ln)
        # `slew=slow` is the one slew setting (fast is the default): the output
        # switches about 1.2 ns later rising and 0.5 ns later falling.
        for a in p["attrs"]:
            if a.split("=", 1)[0] == "slew" and a != "slew=slow":
                die(f"'{a}': the only slew setting is slew=slow (fast is the "
                    f"default)", ln)
        if sig in seen_sig:
            die(f"signal '{sig}' assigned twice", ln)
        seen_sig.add(sig)
        if pin == "auto":
            if role == "test":
                die("role 'test' names a pin the fixture drives, so it cannot be "
                    "'auto' -- there is nothing to place and nothing to resolve", ln)
            continue
        if pin in seen_pins:
            die(f"pin {pin} assigned to both '{seen_pins[pin]}' and '{sig}'", ln)
        seen_pins[pin] = sig
        # A `test` row is a fixture column, not a placement: it does not occupy
        # a pin as far as the fitter is concerned. `placed_pins` is what the
        # device-option checks below ask.
        if role != "test":
            placed_pins[pin] = sig
        if pin in dev["jtag"]:
            die(f"pin {pin} is a JTAG pin and cannot be assigned", ln)
        if pin not in dev["all_pins"]:
            die(f"pin {pin} is not an I/O pin on this package", ln)
        if role == "clk" and pin not in dev["clk"]:
            die(f"role 'clk' must be on a global-clock pin {sorted(dev['clk'])}; got {pin}", ln)
        if role == "clr" and pin not in dev["clr"]:
            die(f"role 'clr' must be on the global-clear pin {sorted(dev['clr'])}; got {pin}", ln)
        if role in ("in", "out", "io") and pin not in legal:
            die(f"pin {pin} is not a usable I/O pin", ln)

    for opt, val in options.items():
        if opt in ONOFF_OPTIONS and val not in ("on", "off"):
            die(f"option '{opt}' takes on|off; got '{val}'")
        if opt == "tpd" and not val.isdigit():
            die(f"option 'tpd' takes a number; got '{val}'")

    # Power-down sets steal a fixed pin; that pin must be free.
    for pd in ("pd1", "pd2"):
        if options.get(pd, "off") == "on":
            for pdpin in dev[pd]:
                if pdpin in placed_pins:
                    die(f"'set {pd} on' needs pin {pdpin} free, but "
                        f"'{placed_pins[pdpin]}' uses it. A fixture that needs to "
                        f"DRIVE that pad wants role 'test', which is a vector "
                        f"column and not a placement.")


def emit_vh(pins, top):
    counts = {r: sum(1 for p in pins if p["role"] == r) for r in ("out", "in", "io")}
    return (
        f"// Auto-generated from {top}.pins by pinspec.py - DO NOT EDIT.\n"
        f"`define PINSPEC_NUM_OUT {counts['out']}\n"
        f"`define PINSPEC_NUM_IN  {counts['in']}\n"
        f"`define PINSPEC_NUM_IO  {counts['io']}\n"
    )


def main():
    ap = argparse.ArgumentParser(description="Validate <top>.pins and emit <top>.pinspec.vh.")
    ap.add_argument("pins", help="path to <top>.pins")
    ap.add_argument("--device", required=True)
    ap.add_argument("--package", required=True)
    ap.add_argument("--top", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--db", default="/opt/prjbureau/database.json")
    a = ap.parse_args()

    dev = load_device(a.db, a.device, a.package)
    pins, options = parse(a.pins)
    validate(pins, options, dev)

    base = f"{a.outdir.rstrip('/')}/{a.top}"
    with open(f"{base}.pinspec.vh", "w") as f:
        f.write(emit_vh(pins, a.top))

    n = {r: sum(1 for p in pins if p["role"] == r) for r in sorted(ROLES)}
    print(f"pinspec: {a.top} on {a.device}/{a.package} -> "
          + ", ".join(f"{k}={v}" for k, v in n.items() if v))


if __name__ == "__main__":
    main()
