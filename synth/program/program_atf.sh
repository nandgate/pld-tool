#!/bin/bash
# Program an ATF1504AS (or other ATF15xx) via ATDH1150USB.
# Usage: program_atf.sh <design.svf>
#
# Runs on the host (not in the yosys-dev container), which has the USB device.
# Install openocd: brew install open-ocd (macOS), apt install openocd (Linux).
#
# LED during programming: GREEN (nSRST).
# NOTE: nTRST (RED) must NOT be asserted during SVF -- it disables the TDO
# path on the ATDH1150USB hardware. RED is safe only after JTAG is done.

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CFG="$SCRIPT_DIR/atdh1150usb.cfg"
SVF="${1:?Usage: $0 <design.svf>}"

if ! command -v openocd >/dev/null 2>&1; then
    echo "Error: openocd not found in PATH." >&2
    echo "macOS: brew install open-ocd    Linux: apt install openocd" >&2
    echo "(This script runs on the host, not inside the yosys-dev container.)" >&2
    exit 127
fi

if ! [ -f "$SVF" ]; then
    echo "Error: $SVF not found" >&2
    echo "Tip: run 'make atf-fit' inside the yosys-dev container to produce the .svf." >&2
    exit 1
fi

echo "Programming $SVF ..."

openocd -f "$CFG" \
  -c "init" \
  -c "ftdi set_signal nSRST 1" \
  -c "svf \"$SVF\"" \
  -c "ftdi set_signal nSRST z" \
  -c "shutdown"
STATUS=$?

if [ $STATUS -eq 0 ]; then
    echo "Programming OK"
    openocd -f "$CFG" \
      -c "init" \
      -c "ftdi set_signal nSRST 1" \
      -c "sleep 2000" \
      -c "ftdi set_signal nSRST z" \
      -c "shutdown" 2>/dev/null
else
    echo "Programming FAILED" >&2
    openocd -f "$CFG" \
      -c "init" \
      -c "ftdi set_signal nTRST 1" \
      -c "sleep 2000" \
      -c "ftdi set_signal nTRST z" \
      -c "shutdown" 2>/dev/null
fi

exit $STATUS
