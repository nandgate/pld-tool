#!/usr/bin/env python3
"""Send an SVF file to svf_player.ino one line per '>' prompt.

usage: python3 send_svf.py <serial port> file.svf    (e.g. /dev/cu.usbserial-XXXX, /dev/ttyUSB0)
needs: pip install pyserial
"""
import sys
import serial

LINE_MAX = 200          # keep in sync with the sketch
TIMEOUT_S = 60          # must exceed your longest RUNTEST wait

port, path = sys.argv[1], sys.argv[2]
ser = serial.Serial(port, 115200, timeout=TIMEOUT_S)   # opening resets the Nano


def wait_prompt():
    """Echo Arduino output until '>' (ready) or '!' (halted)."""
    while True:
        c = ser.read(1)
        if not c:
            sys.exit("\ntimeout waiting for Arduino")
        if c == b">":
            return
        if c == b"!":
            sys.exit("\nplayer halted (see error above)")
        sys.stdout.write(c.decode(errors="replace"))
        sys.stdout.flush()


with open(path, "rb") as f:
    lines = f.read().splitlines()

for n, line in enumerate(lines, 1):
    if len(line) > LINE_MAX:
        sys.exit(f"line {n} is {len(line)} chars; raise LINE_MAX")

wait_prompt()                       # banner + first prompt after reset
for n, line in enumerate(lines, 1):
    ser.write(line + b"\n")
    wait_prompt()
    if n % 100 == 0:
        print(f"\r{n}/{len(lines)}", end="", flush=True)

print(f"\nOK: {len(lines)} lines played")
