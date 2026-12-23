#!/usr/bin/env bash
# Oracle-free gates for synth/gal: nothing here depends on GALasm or any other
# assembler (oracle/build_oracle.sh holds the GALasm comparisons).
#
# Tiers of check, none of them third-party:
#   toolcov_check.py   fuse-level assertions on the tooling's own code paths
#   logicic_check.py   the vector generator vs the fuse map it will be run against
#   fitreport_check.py the fit report (build/<top>-fit.txt) vs the fuse map
#   rtl_check.py       the socket vectors vs the RTL, in iverilog
#   verify.py          each .jed vs its RTL, exhaustively, for designs with no oracle
#
# The FOURTH tier is silicon and lives in test/silicon_gate.py -- it needs a
# programmer and a part, so it cannot run here.
set -euo pipefail
GAL="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$GAL"
FAIL=0

echo "== tool-coverage regression =="
python3 test/toolcov_check.py || FAIL=1

echo
echo "== vector generator vs fuse map =="
python3 test/logicic_check.py || FAIL=1

echo
echo "== fit report vs fuse map =="
python3 test/fitreport_check.py || FAIL=1

echo
echo "== socket vectors vs RTL =="
python3 test/rtl_check.py || FAIL=1

echo
echo "== jed vs RTL (designs with no oracle) =="
for d in cntr parity5 fbex22 onebit; do
    python3 front.py --top "$d" "test/$d.v" -o build >/dev/null 2>&1
    python3 assemble.py "build/$d.json" "test/$d.pins" --top "$d" \
        --device GAL22V10 -o "build/$d.jed" >/dev/null
    python3 verify.py "build/$d.jed" --json "build/$d.json" \
        --pins "test/$d.pins" --top "$d" --device GAL22V10 || FAIL=1
done
python3 front.py --top demux_latch test/demux_latch.v -o build >/dev/null 2>&1
python3 assemble.py build/demux_latch.json test/demux_latch.pins --top demux_latch \
    --device GAL16V8 -o build/demux_latch.jed >/dev/null
python3 verify.py build/demux_latch.jed --json build/demux_latch.json \
    --pins test/demux_latch.pins --top demux_latch --device GAL16V8 || FAIL=1

echo
[ "$FAIL" -eq 0 ] && echo "gates.sh: ALL ORACLE-FREE GATES PASSED" \
                  || { echo "gates.sh: FAILURES ABOVE"; exit 1; }
