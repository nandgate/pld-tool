#!/usr/bin/env python3
"""Emit a POWERHOLD vector file — the TL866II+ used as a bench supply with a timer.

    python3 synth/atf15xx/powerhold.py --seconds 150 -o build/hold.xml   # host
    minipro -p POWERHOLD -T --logicic build/hold.xml &                   # host
    make program                                                         # host

WHY. A breakout sitting in the programmer socket is powered only while minipro
is mid-operation, so JTAG sees `0xffffffff` and neither `make program` nor
`make verify` can reach it. That is half a fact: `begin_transaction` applies
Vcc, `end_transaction` removes it, and a logic test sits between them — so a
long enough vector list holds the part powered for as long as you like, at
roughly 1000 vectors per second.

Every pin is `X` except the power rails, so minipro drives NOTHING: the JTAG
four are free for the JTAG programmer and the board oscillator is left alone. `G`/`V` come
from the board map via `logicic.parse_board`, so the power pinout is stated in
exactly one place — a wrong `G`/`V` mispowers the part.

**DO NOT `kill` A RUNNING HOLD. Size it to the job and let it finish.**
Killing it interrupts a bulk USB transfer mid-flight and desyncs the
programmer's endpoint: every later logic test then fails with
`LIBUSB_ERROR_OVERFLOW`, and even `--version` comes back garbled, until the
TL866 is physically unplugged and replugged.

Do NOT power the breakout externally while it sits in the socket — that puts
the external supply against the TL866's own Vcc driver on DIP 40.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from logicic import NUM_PINS, emit, parse_board, board_map_for, BOARD_MAP   # noqa: E402

# Measured: ~1000 vectors/second through the TL866II+ logic test. Used only to
# turn `--seconds` into a vector count; `--vectors` bypasses it.
VECTORS_PER_SECOND = 1000


def hold_vector(slots, map_path=BOARD_MAP):
    """One vector: G on ground, V on Vcc, X on all 38 other pins."""
    toks = []
    for dip in range(1, NUM_PINS + 1):
        kind = slots[dip].kind
        toks.append("G" if kind == "gnd" else "V" if kind == "vcc" else "X")
    if "V" not in toks or "G" not in toks:
        raise SystemExit(f"powerhold: {map_path} names no VCC or no GND row — "
                         f"refusing to emit a file that would mispower the part")
    return toks


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--seconds", type=float,
                   help=f"how long to hold power, at ~{VECTORS_PER_SECOND} "
                        f"vectors/s. Size it to the job: the hold must NOT be "
                        f"killed, so make it comfortably longer than the "
                        f"programming run it covers.")
    g.add_argument("--vectors", type=int, help="exact vector count instead")
    ap.add_argument("--name", default="POWERHOLD", help="IC name for `minipro -p`")
    ap.add_argument("--voltage", default="5V")
    ap.add_argument("--pins", help="take the board from this design's .pins "
                                   "(its `board` line), as logicic.py does -- so "
                                   "G/V come from the board the part is on")
    ap.add_argument("--board-map", default=None,
                    help=f"the board map when no --pins names one "
                         f"(default {BOARD_MAP.name}); refused if it disagrees "
                         f"with the --pins board")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()

    n = a.vectors if a.vectors else int(a.seconds * VECTORS_PER_SECOND)
    if n < 1:
        raise SystemExit("powerhold: nothing to emit")
    if a.pins:
        map_path = board_map_for(a.pins, a.board_map)
    else:
        map_path = Path(a.board_map) if a.board_map else BOARD_MAP
    slots = parse_board(map_path)
    xml = emit(a.name, [hold_vector(slots, map_path)] * n, a.voltage)

    if a.out:
        Path(a.out).write_text(xml)
        gnd = [d for d in slots if slots[d].kind == "gnd"]
        vcc = [d for d in slots if slots[d].kind == "vcc"]
        print(f"{a.out}: {n} vectors (~{n / VECTORS_PER_SECOND:.0f} s), board {map_path.name}, "
              f"G on DIP {gnd}, V on DIP {vcc}, X on the other "
              f"{NUM_PINS - len(gnd) - len(vcc)}")
        print(f"  minipro -p {a.name} -T --logicic {a.out} &   "
              f"# DO NOT kill it -- let it finish")
    else:
        sys.stdout.write(xml)
    return 0


if __name__ == "__main__":
    sys.exit(main())
