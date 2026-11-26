#!/bin/bash
# Verify an already-programmed ATF15xx WITHOUT (re)programming it, via ATDH1150USB.
# Usage: verify_atf.sh <design.svf>
#
# Runs on the host (not in the yosys-dev container) -- same place, same
# cfg, same LED rules as program_atf.sh.
#
# Takes the SAME design .svf you would program with, derives a verify-only SVF
# from it (svf_verify_only.py strips the erase + program vectors and keeps the
# device-readback compare vectors), and plays only that. Each stored fuse word
# is read back and compared against this design under MASK; a mismatch makes
# OpenOCD's `svf` command fail. Nothing is erased or written either way.
#
#   PASS => the device currently holds this exact design.
#   FAIL => it does not (blank, a different design, or a bad bit).
#
# LED during verify: GREEN (nSRST). nTRST (RED) must NOT be asserted -- it
# disables the TDO path on the ATDH1150USB, which would break the readback.

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CFG="$SCRIPT_DIR/atdh1150usb.cfg"
FILTER="$SCRIPT_DIR/svf_verify_only.py"
SVF="${1:?Usage: $0 <design.svf>}"

if ! command -v openocd >/dev/null 2>&1; then
    echo "Error: openocd not found in PATH." >&2
    echo "macOS: brew install open-ocd    Linux: apt install openocd" >&2
    echo "(This script runs on the host, not inside the yosys-dev container.)" >&2
    exit 127
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 not found in PATH (needed to derive the verify-only SVF)." >&2
    exit 127
fi

if ! [ -f "$SVF" ]; then
    echo "Error: $SVF not found" >&2
    echo "Tip: run 'make atf-fit' inside the yosys-dev container to produce the .svf." >&2
    exit 1
fi

VSVF="${SVF%.svf}_verify.svf"
if ! python3 "$FILTER" "$SVF" "$VSVF"; then
    echo "Error: could not derive a verify-only SVF from $SVF" >&2
    exit 1
fi

echo "Verifying device against $SVF ..."

openocd -f "$CFG" \
  -c "init" \
  -c "ftdi set_signal nSRST 1" \
  -c "svf \"$VSVF\"" \
  -c "ftdi set_signal nSRST z" \
  -c "shutdown"
STATUS=$?

if [ $STATUS -eq 0 ]; then
    echo "VERIFY PASSED -- device holds this design."
    openocd -f "$CFG" \
      -c "init" \
      -c "ftdi set_signal nSRST 1" \
      -c "sleep 2000" \
      -c "ftdi set_signal nSRST z" \
      -c "shutdown" 2>/dev/null
else
    echo "VERIFY FAILED -- device does NOT match this design (it was not reprogrammed)." >&2
    openocd -f "$CFG" \
      -c "init" \
      -c "ftdi set_signal nTRST 1" \
      -c "sleep 2000" \
      -c "ftdi set_signal nTRST z" \
      -c "shutdown" 2>/dev/null
fi

exit $STATUS
