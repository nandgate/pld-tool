#!/bin/bash
# Program or verify an ATF15xx over JTAG through the Arduino Nano SVF player
# (svf_player/). `make program` and `make verify` run this.
#
#   nano.sh program <design.svf>   erase, program and verify the part
#   nano.sh verify  <design.svf>   read the part back and compare; writes nothing
#
# Runs on the host. Needs, once per machine (svf_player/README.md, "Setup"):
#   - the sketch loaded on the Nano, and the Nano wired to the target's JTAG;
#   - svf_player/venv with pyserial;
#   - SVF_PLAYER_PORT set to the Nano's serial port in your shell's startup
#     file, e.g. `export SVF_PLAYER_PORT=/dev/cu.usbserial-1410` (macOS) or
#     `/dev/ttyUSB0` (Linux).
#
# verify plays a verify-only SVF derived from the same file (svf_verify_only.py
# drops the erase and program vectors and keeps the readback compares), so the
# part is checked against this design and left as it is.

MODE="${1:-}"
SVF="${2:-}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TOOL="$(cd "$SCRIPT_DIR/../.." && pwd)"
PLAYER="$TOOL/svf_player"
PY="$PLAYER/venv/bin/python"

if [ "$MODE" != program ] && [ "$MODE" != verify ] || [ -z "$SVF" ]; then
    echo "usage: $0 program|verify <design.svf>" >&2
    exit 2
fi
if [ -z "$SVF_PLAYER_PORT" ]; then
    echo "Error: SVF_PLAYER_PORT is not set. Set it to the Nano's serial port" >&2
    echo "in your shell's startup file, e.g." >&2
    echo "  export SVF_PLAYER_PORT=/dev/cu.usbserial-XXXX    # macOS: ls /dev/cu.usbserial*" >&2
    echo "  export SVF_PLAYER_PORT=/dev/ttyUSB0              # Linux: ls /dev/ttyUSB* /dev/ttyACM*" >&2
    exit 1
fi
if ! [ -e "$SVF_PLAYER_PORT" ]; then
    echo "Error: no serial port $SVF_PLAYER_PORT -- is the Nano plugged in?" >&2
    exit 1
fi
if ! [ -x "$PY" ]; then
    echo "Error: $PY not found. Make the Python environment once:" >&2
    echo "  cd $PLAYER && python3 -m venv venv && venv/bin/pip install pyserial" >&2
    exit 1
fi
if ! [ -f "$SVF" ]; then
    echo "Error: $SVF not found" >&2
    exit 1
fi

if [ "$MODE" = verify ]; then
    PLAY="${SVF%.svf}_verify.svf"
    python3 "$SCRIPT_DIR/svf_verify_only.py" "$SVF" "$PLAY" || {
        echo "Error: could not derive a verify-only SVF from $SVF" >&2
        exit 1
    }
    echo "Verifying the part against $SVF ..."
else
    PLAY="$SVF"
    echo "Programming $SVF ..."
fi

"$PY" "$PLAYER/send_svf.py" "$SVF_PLAYER_PORT" "$PLAY"
STATUS=$?

if [ "$MODE" = verify ]; then
    if [ $STATUS -eq 0 ]; then
        echo "VERIFY PASSED -- the part holds this design."
    else
        echo "VERIFY FAILED -- the part does NOT match this design (it was not reprogrammed)." >&2
    fi
else
    if [ $STATUS -eq 0 ]; then
        echo "Programming OK"
    else
        echo "Programming FAILED" >&2
    fi
fi
exit $STATUS
