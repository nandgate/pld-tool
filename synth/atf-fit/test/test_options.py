#!/usr/bin/env python3
"""Gate: `.pins` device options (`set <option> <value>`) reach the bitstream.

A `set` line that is read and then ignored is the worst outcome: `set security
on` would produce an unprotected bitstream, and `set keeper off` held pads where
the design asked for floating ones, with no diagnostic. Same class as the pin attributes one level up
(`test_pack.py` section D).

WHAT IS CHECKED, and where each expectation comes from:

  * the config fuse each option sets, and that it sets NOTHING ELSE — `on` and
    `off` differ in exactly that field; the fuse numbers are not restated here,
    they are read from the database, so this cannot drift from
    `model.DEVICE_OPTION_FIELD`;
  * an option the `.pins` does not set takes its default, and the defaults ARE
    restated here, as the decision they are: the keeper ON, pd1/pd2 off. No
    `set` line must give the same bitstream as `set <option> <default>`;
  * `security` is the JEDEC **G field** (`G1`), not a fuse;
  * every refusal fires BY NAME — an option this fitter cannot honour, a value
    it cannot deliver, an unknown option, a malformed line, and a PD pin the
    design already placed a signal on.

Bare stdlib + z3. Run: `python3 test/test_options.py`.
"""

import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
REPO = ROOT.parent.parent

import jesd                                              # noqa: E402
from model import Device, DEVICE_OPTION_FIELD, PIN_ATTR_FIELD, extract_field   # noqa: E402
from pack import pack, parse_device_options, PackError   # noqa: E402
from solver import place_and_route                       # noqa: E402
from assemble import assemble_logic                      # noqa: E402

WORDS = REPO / "tests/fbrep/build/fbrep.words.json"
PINS = REPO / "tests/fbrep/fbrep.pins"

# The pad `set pd1 on` claims, named the way PINS names its pins. TQFP 5 is the
# PD1 pin; under `board breakout` that pad is DIP 10.
sys.path.append(str(REPO / "synth" / "atf15xx"))
import pinsfile                                              # noqa: E402
_spec = pinsfile.load(PINS)
PD1_TOKEN = (str(next(k for k, s in _spec.board.slots.items() if s.tqfp == 5))
             if _spec.board else "5")


# The defaults, restated as the decisions they are -- not read from
# `model.DEVICE_OPTION_DEFAULT`, so changing that table cannot pass this gate.
DEFAULTS = {"keeper": "on", "pd1": "off", "pd2": "off"}


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return bool(cond)


def build(pins_text, td):
    p = Path(td) / "t.pins"
    p.write_text(pins_text)
    dev = Device("ATF1504AS")
    design = pack(str(WORDS), str(p))
    return dev, design, assemble_logic(dev, place_and_route(dev, design))


def main():
    if not WORDS.exists():
        # A gate that cannot run must not pass (a skipped gate is a passing gate).
        print(f"FAIL: {WORDS} not built -- run `make atf-fit` in tests/fbrep/ first")
        return 1
    ok = True
    base = PINS.read_text()

    with tempfile.TemporaryDirectory() as td:
        print("A. each option sets exactly its own config field; unset = its default")
        dev, _, plain = build(base, td)
        for opt, (field, on, off) in sorted(DEVICE_OPTION_FIELD.items()):
            _, _, onf = build(base + f"\nset {opt} on\n", td)
            _, _, offf = build(base + f"\nset {opt} off\n", td)
            diff = [i for i, (a, b) in enumerate(zip(onf, offf)) if a != b]
            spec = dev._d["config"][field]
            ok &= check(diff == sorted(spec["fuses"]),
                        f"set {opt} on vs off -> differ in exactly config/{field} "
                        f"{spec['fuses']}")
            ok &= check(extract_field(onf, spec) == spec["values"][on],
                        f"set {opt} on -> {field} = {on}")
            ok &= check(extract_field(offf, spec) == spec["values"][off],
                        f"set {opt} off -> {field} = {off}")
            default = DEFAULTS[opt]
            ok &= check(list(plain) == list(onf if default == "on" else offf),
                        f"no `set {opt}` line -> the `set {opt} {default}` bitstream")

        print("\nB. security is the JEDEC G field, not a fuse")
        _, design, sec = build(base + "\nset security on\n", td)
        ok &= check(list(sec) == list(plain),
                    "set security on changes 0 fuses (it is not in the array)")
        ok &= check(design["options"].get("security") == "on",
                    "the option reaches the design dict, so `fit.py` can emit it")
        ok &= check("G1*" in jesd.write_jed(sec, security=True),
                    "write_jed(security=True) emits `G1*`")
        ok &= check("G1*" not in jesd.write_jed(sec), "and omits it otherwise")

        print("\nC. every refusal fires, by name")
        for text, want in (
                ("set tpd 10", "tpd"),
                ("set jtag off", "jtag"),
                ("set optimize off", "optimize"),
                ("set wibble on", "unknown device option"),
                ("set keeper maybe", "takes on|off"),
                ("set keeper", "needs: set <option> <value>")):
            p = Path(td) / "r.pins"
            p.write_text(base + "\n" + text + "\n")
            try:
                parse_device_options(str(p))
                ok &= check(False, f"`{text}` is refused")
            except PackError as e:
                ok &= check(want in str(e), f"`{text}` -> {str(e)[:58]}...")

        print("\nD. a PD pin the design already uses is refused")
        # Move y1 onto the PD1 pad. `base` is a real project file, so it names
        # its pins in whatever numbering IT uses -- breakout DIP under a `board`
        # line, not TQFP. A literal `base.replace("y1       14   out", ...)`
        # stops matching the day the file is reformatted, and the clash is never
        # built -- so anchor on the signal name, not on a spelling of a pin
        # number that lives in another file.
        clash = re.sub(r"(?m)^y1\s+\S+(\s+out\b)",
                       lambda m: f"y1     {PD1_TOKEN}{m.group(1)}", base)
        assert "y1" in clash and f" {PD1_TOKEN} " in clash, "clash row not rewritten"
        p = Path(td) / "c.pins"
        p.write_text(clash + "\nset pd1 on\n")
        try:
            pack(str(WORDS), str(p))
            ok &= check(False, "pd1 on + a signal on pin 5 is refused")
        except PackError as e:
            ok &= check("pin 5" in str(e) and "y1" in str(e),
                        f"-> {str(e)[:64]}...")

        print("\nE. each pin attribute changes its own macrocell field, and nothing else")
        # The expectation is stated HERE, not read from `model.PIN_ATTR_FIELD`:
        # a loop over that table would delete an entry's check along with the
        # entry, and the gate would still pass. Mutations:
        # drop an entry from `model.PIN_ATTR_FIELD` (pack refuses it), or skip
        # the attribute loop in `assemble` (every E check fails).
        expected = {"opencol": ("output_driver", "open_drain"),
                    "lowpower": ("low_power", "on"),
                    "slew=slow": ("slew_rate", "slow")}
        ok &= check(set(expected) == set(PIN_ATTR_FIELD),
                    f"the fitter's attribute table is exactly {sorted(expected)}")
        plain_logic = place_and_route(dev, pack(str(WORDS), str(PINS)))
        y1_mc = plain_logic["outputs"]["y1"]["mc"]
        for attr, (field, value) in sorted(expected.items()):
            text = re.sub(r"(?m)^(y1\s+\S+\s+out)\b", rf"\1 {attr}", base)
            assert f" {attr}" in text, f"y1 row not rewritten for {attr}"
            p = Path(td) / "e.pins"
            p.write_text(text)
            try:
                d = pack(str(WORDS), str(p))
                logic = place_and_route(dev, d)
                fuses = assemble_logic(dev, logic)
            except PackError as e:
                ok &= check(False, f"`{attr}` on y1 -> refused: {str(e)[:50]}")
                continue
            spec = dev._d["macrocells"][y1_mc][field]
            diff = [i for i, (a, b) in enumerate(zip(plain, fuses)) if a != b]
            ok &= check(logic["outputs"]["y1"]["mc"] == y1_mc and diff
                        and set(diff) <= set(spec["fuses"])
                        and extract_field(fuses, spec) == spec["values"][value],
                        f"`{attr}` on y1 -> {y1_mc}.{field} = {value}, and only "
                        f"those fuses ({len(diff)})")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
