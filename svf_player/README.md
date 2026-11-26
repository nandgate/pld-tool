# svf_player

Programs an ATF15xx over JTAG from an SVF file, through an Arduino Nano.
`svf_player.ino` runs on the Nano and bit-bangs JTAG; `send_svf.py` runs on the
host and sends the SVF one line at a time. The sketch's header lists its pins
and the SVF it accepts.

Tested on macOS with the ATF1504AS breakout at 5 V: the counter example
programmed and verified in 73 s.

## Setup

1. Load `svf_player.ino` onto the Nano with the Arduino IDE.
2. In this folder: `python3 -m venv venv && venv/bin/pip install pyserial`.
3. Set `SVF_PLAYER_PORT` to the Nano's serial port in your shell's startup file:
   `/dev/cu.usbserial-…` on macOS (`ls /dev/cu.usbserial*`), `/dev/ttyUSB0` or
   `/dev/ttyACM0` on Linux (your user must be in the `dialout` group).

Power the CPLD at 5 V, the Nano's I/O level; at 3.3 V the IDCODE check fails.
Only one JTAG master at a time: unplug any other programmer.

## Use

`make program` and `make verify` run it (`synth/program/nano.sh`). By hand:

```
venv/bin/python send_svf.py <port> <file.svf>
```

It ends `OK: <n> lines played` (exit 0), or the sketch prints
`E <line>: <message>` and stops (exit 1). A run stopped partway can leave the
part in programming mode: power-cycle it or play a complete SVF.

- `timeout waiting for Arduino`: no prompt within 60 s — check the port and that
  the sketch is loaded.
- `E 15: TDO mismatch … got FFFFFC59`: the IDCODE check failed; the part's TAP
  took an extra TCK edge. Check the 5 V supply, then the TCK wiring.
- `line N is M chars; raise LINE_MAX`: raise it in both files and re-upload.
