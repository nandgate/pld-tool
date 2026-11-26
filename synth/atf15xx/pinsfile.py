#!/usr/bin/env python3
"""pinsfile.py - the one parser for `<top>.pins`, and for board maps.

Standard library only: `logicic.py` imports it on the host, where there is no
Yosys and no z3. `pinspec.py`, the fitter (`atf-fit/pack.py`) and `logicic.py`
all read a `.pins` through this module, so they cannot disagree about which pin
a signal is on.

EVERY LINE IS PARSED OR REFUSED. Nothing is skipped: a line one consumer
ignored would fit a design to one pin and test it on another.

THE `test` ROLE: A COLUMN THAT IS NOT A PLACEMENT
------------------------------------------------
Every other role is a request to the fitter. A `test` row is a pin only the
socket test drives:

    PD    10   test        # DIP 10 = TQFP 5, the PD1 pad
    set pd1 on

With `set pd1 on` the PD1 pad is the power-down input: reserved to the fitter,
yet the test must drive it, and a vector column exists only where a `.pins` row
does. A `test` row must name a real pin; `auto` is refused. Its consumers:
  * `pinspec.py`  - never counted in the `PINSPEC_NUM_*` defines, refused if it
                    carries a pin attribute, and invisible to the `set pd1/pd2`
                    "that pin must be free" rule;
  * `pack.py`     - never looked up: a `test` row has no RTL port;
  * `logicic.py`  - a driven column, in file order alongside `in`, in both
                    combinational and `--sequential` mode.

THE BOARD DIRECTIVE
-------------------
`board <name>` puts the file's pin numbers in the board's numbering instead of
the device's. Without it, numbers are TQFP44.

    board breakout

    Y0    5    out        # DIP 5, resolves to TQFP 42
    Y1   33    out        # DIP 33, resolves to TQFP 30

DIP 1-40 overlaps TQFP 1-44, so `Y0 5 out` names two different pins depending
on that one line; that is why `load()` raises rather than skipping anything.

`<name>` is looked up in two places:

  1. `<name>-map.txt` beside the `.pins`, for a one-off rig;
  2. `boards/<name>-map.txt` under the tool root, for board support that ships
     with the tool;

and otherwise an error names both.

A BOARD MAP CANNOT BE CHECKED BY SOFTWARE. Flip a row and the design is fitted
to the wrong pin and tested on the same wrong pin, so every gate still passes.
Check an edit to a map against the board itself.

BOARD MAP FORMAT
----------------
Free-form header, then one row per board pin:

    <key>   <tqfp>   <label>

`<key>` is what a `.pins` writes: a DIP number on the breakout, or a name on a
board whose silkscreen uses names. `<tqfp>` is the device pin, a comma-separated
list for a power rail (`4,16,24,36`), or a number with a trailing `*` (the map's
own footnote marker). `<label>` names it: `GND` and `VCC` mark rails, `OSC` marks
a pin an on-board oscillator drives. A line with fewer than three fields is header
text and is skipped: board maps are documents people read, unlike `.pins`.
"""

import re
from pathlib import Path

# The tool's root: two folders above this file.
TOOL_ROOT = Path(__file__).resolve().parents[2]
BOARDS_DIR = TOOL_ROOT / "boards"

# Every role but `test` tells the fitter where a signal goes; a `test` row only
# gives the socket test a column (module docstring).
ROLES = ("in", "out", "io", "clk", "clr", "test")

# A rail carries no signal; every other kind is a pin a design may claim. `osc`
# is allowed: DIP 38/39 reach TQFP 37, the GCLK1 pad, so a design can take its
# clock from the board oscillator.
RAIL_KINDS = ("gnd", "vcc")


class PinsError(Exception):
    """A `.pins` or board map that cannot be read as written."""


# ---- board maps ------------------------------------------------------------

class Slot:
    """One pin of a board: what the board calls it, and where it lands."""

    __slots__ = ("key", "tqfp", "label", "kind", "rail_pins")

    def __init__(self, key, tqfp, label, kind, rail_pins=()):
        self.key, self.tqfp, self.label, self.kind = key, tqfp, label, kind
        # A rail's device pins (`4,16,24,36`), for the fit report. `tqfp` stays
        # None for a rail: it carries no signal.
        self.rail_pins = tuple(rail_pins)

    def __repr__(self):                                    # pragma: no cover
        return f"<{self.key} TQFP{self.tqfp} {self.label} {self.kind}>"


class Board:
    """A board map: board-side key -> device pin."""

    def __init__(self, name, path, slots):
        self.name, self.path, self.slots = name, path, slots

    def resolve(self, token, where=""):
        """Board key -> TQFP pin, refusing by name what carries no signal."""
        slot = self.slots.get(token)
        if slot is None:
            raise PinsError(
                f"{where}board '{self.name}' has no pin '{token}' "
                f"({self.path}).\n       it has: {self._key_summary()}")
        if slot.kind in RAIL_KINDS:
            raise PinsError(
                f"{where}board '{self.name}' pin '{token}' is {slot.label}, "
                f"which carries no signal ({self.path})")
        return slot.tqfp

    def _key_summary(self):
        keys = list(self.slots)
        if len(keys) > 12:
            return f"{', '.join(keys[:6])} ... {', '.join(keys[-3:])}"
        return ", ".join(keys)


def parse_board(path, name=None):
    """Parse a board map file -> :class:`Board`."""
    path = Path(path)
    if not path.exists():
        raise PinsError(f"board map not found: {path}")
    slots = {}
    for lineno, line in enumerate(path.read_text().splitlines(), 1):
        f = line.split("#", 1)[0].split()
        if len(f) < 3:
            continue                       # header text; maps are documents
        key, tqfp_field, label = f[0], f[1], f[2]
        upper = label.upper()
        rails = ()
        if upper in ("GND", "VCC"):
            kind, tqfp = upper.lower(), None
            rails = tuple(int(p) for p in tqfp_field.split(",") if p.strip().isdigit())
        elif upper == "OSC":
            kind, tqfp = "osc", _board_pin(tqfp_field, path, lineno)
        else:
            kind, tqfp = "io", _board_pin(tqfp_field, path, lineno)
        if key in slots:
            raise PinsError(f"{path}:{lineno}: board pin '{key}' listed twice")
        slots[key] = Slot(key, tqfp, label, kind, rails)
    if not slots:
        raise PinsError(f"{path}: no board pin rows "
                        f"(want `<key> <tqfp> <label>`)")
    return Board(name or path.stem, path, slots)


def _board_pin(field, path, lineno):
    """`37`, or `37*` (the map's own footnote marker). Rails never reach here."""
    bare = field.rstrip("*")
    if not bare.isdigit():
        raise PinsError(f"{path}:{lineno}: device pin must be a number, "
                        f"a number with '*', or a rail list; got {field!r}")
    return int(bare)


def find_board(name, project_dir, boards_dir=BOARDS_DIR):
    """The project's own map first, then the tool's. Raises naming both."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise PinsError(f"board name {name!r} may only contain letters, digits, "
                        f"'-' and '_'")
    local = Path(project_dir) / f"{name}-map.txt"
    shipped = Path(boards_dir) / f"{name}-map.txt"
    for candidate in (local, shipped):
        if candidate.exists():
            return parse_board(candidate, name)
    known = sorted(p.name[:-len("-map.txt")]
                   for p in Path(boards_dir).glob("*-map.txt")) \
        if Path(boards_dir).is_dir() else []
    raise PinsError(
        f"unknown board '{name}'.\n"
        f"       looked for: {local}\n"
        f"              and: {shipped}\n"
        f"       the tool ships: {', '.join(known) if known else '(none)'}")


# ---- the .pins file --------------------------------------------------------

class PinRow:
    """One pin row. `token` is as written; `pin` is always TQFP, or None."""

    __slots__ = ("signal", "token", "pin", "role", "attrs", "lineno")

    def __init__(self, signal, token, pin, role, attrs, lineno):
        self.signal, self.token, self.pin = signal, token, pin
        self.role, self.attrs, self.lineno = role, attrs, lineno

    @property
    def placed(self):
        return self.pin is not None

    def where(self):
        """How this row was written, for a message about the pin it names."""
        return self.token if self.pin is None or self.token == str(self.pin) \
            else f"{self.token} (TQFP {self.pin})"

    def __repr__(self):                                    # pragma: no cover
        return f"<{self.signal} {self.token}->{self.pin} {self.role}>"


class Spec:
    """A parsed `.pins`. `rows` is in file order, which names the columns of
    `build/<top>.truth`."""

    def __init__(self, path, board, rows, options):
        self.path, self.board, self.rows, self.options = path, board, rows, options

    @property
    def placed(self):
        return [r for r in self.rows if r.placed]

    def pins_by_signal(self):
        """{signal: tqfp} for placed rows only -- `auto` has no pin."""
        return {r.signal: r.pin for r in self.rows if r.placed}

    def of_role(self, *roles):
        return [r for r in self.rows if r.role in roles]


def load(path, boards_dir=BOARDS_DIR):
    """Parse `<top>.pins` -> :class:`Spec`, resolving `board` to TQFP pins."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise PinsError(f"no such .pins file: {path}")

    board = None
    board_lineno = None
    rows, options, seen = [], {}, {}

    for lineno, raw in enumerate(text.splitlines(), 1):
        tok = raw.split("#", 1)[0].split()
        if not tok:
            continue
        where = f"{path}:{lineno}: "

        if tok[0] == "board":
            if len(tok) != 2:
                raise PinsError(f"{where}`board` needs exactly a name: "
                                f"`board <name>`")
            if board is not None:
                raise PinsError(f"{where}a second `board` line; the first is on "
                                f"line {board_lineno}. One file, one board.")
            if rows:
                raise PinsError(f"{where}`board` must come before the first pin "
                                f"row -- rows above it would mean TQFP numbers "
                                f"and rows below it board numbers")
            board = find_board(tok[1], path.parent, boards_dir)
            board_lineno = lineno
            continue

        if tok[0] == "set":
            if len(tok) != 3:
                raise PinsError(f"{where}`set` needs: set <option> <value>")
            options[tok[1]] = tok[2]
            continue

        if len(tok) < 3:
            raise PinsError(
                f"{where}not a pin row, a `set` or a `board`: {' '.join(tok)!r}\n"
                f"       want `<signal> <pin|auto> <role> [attr ...]`")

        signal, token, role = tok[0], tok[1], tok[2]
        if role not in ROLES:
            raise PinsError(f"{where}role is required and must be one of "
                            f"{', '.join(ROLES)}; got {role!r}")
        if signal in seen:
            raise PinsError(f"{where}signal {signal!r} is already assigned on "
                            f"line {seen[signal]}")
        seen[signal] = lineno

        if token == "auto":
            pin = None
        elif board is not None:
            pin = board.resolve(token, where)
        elif token.isdigit():
            pin = int(token)
        else:
            raise PinsError(f"{where}pin must be a number or `auto`; got "
                            f"{token!r}.\n       (a board-side name needs a "
                            f"`board <name>` line above it)")
        rows.append(PinRow(signal, token, pin, role, tok[3:], lineno))

    if not rows and not options:
        raise PinsError(f"{path}: no pin rows and no `set` lines")
    _check_pin_collisions(rows, path)
    return Spec(path, board, rows, options)


def _check_pin_collisions(rows, path):
    """Two signals on one device pin. Worth its own check because with a board
    map the two rows can look different -- DIP 6 and TQFP 43 are the same pad."""
    owner = {}
    for r in rows:
        if not r.placed:
            continue
        if r.pin in owner:
            first = owner[r.pin]
            raise PinsError(
                f"{path}:{r.lineno}: TQFP {r.pin} is assigned to both "
                f"{first.signal!r} (line {first.lineno}, as {first.where()}) "
                f"and {r.signal!r} (as {r.where()})")
        owner[r.pin] = r
