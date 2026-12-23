#!/usr/bin/env bash
# Build GALasm, an independent reference assembler, and compare this flow's
# fuse maps with its output.
#
# This is development tooling, so it may assume a POSIX build environment
# (git + gcc + make). The thing it validates, assemble.py, is pure,
# platform-neutral Python.
#
# Usage:  ./build_oracle.sh [dest_dir]   (default: /tmp/GALasm)
#         then:  $dest/src/galasm <design>.pld   -> <design>.jed
#
# After building the oracle it runs two validation gates (set -e aborts on
# failure): the oracle diffs (assemble.py vs the GALasm reference) and the
# tool-coverage regression (test/toolcov_check.py).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GAL="$(dirname "$HERE")"
DEST="${1:-/tmp/GALasm}"
if [ ! -x "$DEST/src/galasm" ]; then
    rm -rf "$DEST"
    git clone --depth 1 https://github.com/daveho/GALasm.git "$DEST"
    make -C "$DEST/src"
fi
echo "galasm ready: $DEST/src/galasm"

echo
echo "== oracle validation: assemble.py vs the GALasm reference (oracle/*.jed) =="
(
    cd "$GAL"
    ORACLE_FAIL=0
    # decode2: bit-exact encoding proof (must be zero logic diffs).
    python3 front.py --top decode2 test/decode2.v -o build >/dev/null
    python3 assemble.py build/decode2.json test/decode2.pins --top decode2 \
        --diff oracle/decode2.jed || ORACLE_FAIL=1
    # decode1, busdec: functional equivalence — the fuse maps legitimately differ
    # by output polarity (abc picks the cheaper active-low cover), so compare the
    # decoded function, not the bits.
    for d in decode1 busdec; do
        python3 front.py --top "$d" "test/$d.v" -o build >/dev/null
        python3 assemble.py "build/$d.json" "test/$d.pins" --top "$d" \
            -o "build/$d.jed" >/dev/null
        python3 verify.py "build/$d.jed" --jed "oracle/$d.jed" || ORACLE_FAIL=1
    done

    # GAL22V10 REGISTERED mode (per-OLMC S1/ac1=0; no global mode). reg22:
    # bit-exact (D-FF + register feedback Q1<=Q0 — proves ac1=0 and the /Q
    # feedback column flip). cnt22: functional 3-bit counter (multi-term
    # next-state + self-feedback; abc may pick a different polarity).
    python3 front.py --top reg22 test/reg22.v -o build >/dev/null
    python3 assemble.py build/reg22.json test/reg22.pins --top reg22 \
        --device GAL22V10 --sig REG22 --diff oracle/reg22.jed || ORACLE_FAIL=1
    python3 front.py --top cnt22 test/cnt22.v -o build >/dev/null
    python3 assemble.py build/cnt22.json test/cnt22.pins --top cnt22 \
        --device GAL22V10 -o build/cnt22.jed >/dev/null
    python3 verify.py build/cnt22.jed --jed oracle/cnt22.jed --device GAL22V10 || ORACLE_FAIL=1
    # arst: global async reset -> the AR product term (row 0). Bit-exact (D-FF +
    # feedback + single-literal AR=RST): `always @(posedge clk or posedge rst)`,
    # mapped to AR on the 22V10.
    python3 front.py --top arst test/arst.v -o build >/dev/null
    python3 assemble.py build/arst.json test/arst.pins --top arst \
        --device GAL22V10 --sig ARST --diff oracle/arst.jed || ORACLE_FAIL=1
    # probe22: one single-literal output on EVERY one of the ten OLMCs. Bit-exact.
    # The only 22V10 oracle that reaches pins 19-23, so it is the sole independent
    # check on OLMC_START_ROW[5..9], PIN_TO_COL for the upper OLMC pins, and -- since
    # config_index reverses -- the lower half of the config array. Sibling of
    # probe16/probe20. (OLMC_SIZE is NOT covered here: a wrong budget moves no fuse.
    # toolcov_check.py's OLMC-budget block asserts that table separately.)
    python3 front.py --top probe22 test/probe22.v -o build >/dev/null
    python3 assemble.py build/probe22.json test/probe22.pins --top probe22 \
        --device GAL22V10 --sig PROBE22 --diff oracle/probe22.jed || ORACLE_FAIL=1
    # probe22n: the active-LOW twin -- the xor(S0) bit driven to 0 on all ten OLMCs.
    # probe22 covers only the active-high case, and every other active-low output in
    # the repo sits on pin 15, so before this a mutation breaking active-low on
    # OLMCs 5..9 alone survived the ENTIRE gate. 3-input NANDs, so active-low is the
    # cheaper cover for both tools and the diff stays bit-exact (a plain `~a` is not:
    # abc folds it into a complement literal and stays active-high).
    python3 front.py --top probe22n test/probe22n.v -o build >/dev/null
    python3 assemble.py build/probe22n.json test/probe22n.pins --top probe22n \
        --device GAL22V10 --sig PROBE22N --diff oracle/probe22n.jed || ORACLE_FAIL=1
    # aset: global async SET-to-1, mixed with an async reset-to-0 off the same
    # signal. Bit-exact. There is no async preset on a GAL -- AR only clears the
    # FLOP -- but the OLMC's S0 XOR is downstream of the register, so an
    # active-low macrocell storing !Q reads 1 at the pin when AR fires. This gate
    # also pins the register-feedback rule that makes it work: q1 reads q0 (an
    # active-low registered pin) on the TRUE column, un-flipped.
    python3 front.py --top aset test/aset.v -o build >/dev/null
    python3 assemble.py build/aset.json test/aset.pins --top aset \
        --device GAL22V10 --sig ASET --diff oracle/aset.jed || ORACLE_FAIL=1
    # arstn, asetn: arst and aset with the control ACTIVE-LOW. Bit-exact. The AR
    # term is the complement literal /RSTN; nothing else moves.
    for d in arstn asetn; do
        python3 front.py --top "$d" "test/$d.v" -o build >/dev/null
        python3 assemble.py "build/$d.json" "test/$d.pins" --top "$d" \
            --device GAL22V10 --sig "$(echo "$d" | tr a-z A-Z)" \
            --diff "oracle/$d.jed" || ORACLE_FAIL=1
    done
    # sp: shared sync preset -> the SP product term (row 131). Bit-exact. The one
    # sync reset the flow does NOT fold ($_SDFF_PP1_ preserved in synth_sop.ys).
    python3 front.py --top sp test/sp.v -o build >/dev/null
    python3 assemble.py build/sp.json test/sp.pins --top sp \
        --device GAL22V10 --sig SP --diff oracle/sp.jed || ORACLE_FAIL=1
    # regio: registered output driven through a per-pin tri-state OE (Q.R + Q.E).
    # Bit-exact — proves registered + OE coexist on one 22V10 macrocell.
    python3 front.py --top regio test/regio.v -o build >/dev/null
    python3 assemble.py build/regio.json test/regio.pins --top regio \
        --device GAL22V10 --sig REGIO --diff oracle/regio.jed || ORACLE_FAIL=1

    # GAL16V8 (simple mode). probe16: bit-exact (single literals across all 8
    # OLMCs). dec16: functional (the OR polarity-diverges like decode1).
    python3 front.py --top probe16 test/probe16.v -o build >/dev/null
    python3 assemble.py build/probe16.json test/probe16.pins --top probe16 \
        --device GAL16V8 --sig PROBE16 --diff oracle/probe16.jed || ORACLE_FAIL=1
    python3 front.py --top dec16 test/dec16.v -o build >/dev/null
    python3 assemble.py build/dec16.json test/dec16.pins --top dec16 \
        --device GAL16V8 -o build/dec16.jed >/dev/null
    python3 verify.py build/dec16.jed --jed oracle/dec16.jed --device GAL16V8 || ORACLE_FAIL=1

    # GAL16V8 COMPLEX mode (tri-state, 7 PT + OE). cplxp: bit-exact (always-on O0
    # dragged into complex + tri-state O7 with a 2-literal OE; single-literal data
    # so no polarity divergence). cplx1: functional (abc picks a cheaper active-low
    # cover for a3|a4, so the fuse map legitimately differs — compare the function).
    python3 front.py --top cplxp test/cplxp.v -o build >/dev/null
    python3 assemble.py build/cplxp.json test/cplxp.pins --top cplxp \
        --device GAL16V8 --sig CPLXP --diff oracle/cplxp.jed || ORACLE_FAIL=1
    python3 front.py --top cplx1 test/cplx1.v -o build >/dev/null
    python3 assemble.py build/cplx1.json test/cplx1.pins --top cplx1 \
        --device GAL16V8 -o build/cplx1.jed >/dev/null
    python3 verify.py build/cplx1.jed --jed oracle/cplx1.jed --device GAL16V8 || ORACLE_FAIL=1

    # GAL16V8 bidirectional feedback: fbex — an I/O pin (p13) tri-state-driven AND
    # read back into another output. Bit-exact (single-AND data, no polarity split);
    # proves the pin->feedback-column map (pins 13-18) against GALasm.
    python3 front.py --top fbex test/fbex.v -o build >/dev/null
    python3 assemble.py build/fbex.json test/fbex.pins --top fbex \
        --device GAL16V8 --sig FBEX --diff oracle/fbex.jed || ORACLE_FAIL=1

    # GAL20V8 (24-pin sibling; shares the _galv8 core). probe20: simple-mode
    # bit-exact (single literals across all 8 OLMCs — pins/columns/config addrs).
    # cfb20: complex + feedback bit-exact (tri-state I/O read back + always-on).
    python3 front.py --top probe20 test/probe20.v -o build >/dev/null
    python3 assemble.py build/probe20.json test/probe20.pins --top probe20 \
        --device GAL20V8 --sig PROBE20 --diff oracle/probe20.jed || ORACLE_FAIL=1
    python3 front.py --top cfb20 test/cfb20.v -o build >/dev/null
    python3 assemble.py build/cfb20.json test/cfb20.pins --top cfb20 \
        --device GAL20V8 --sig CFB20 --diff oracle/cfb20.jed || ORACLE_FAIL=1

    # REGISTERED mode (SYN=0/AC0=1, D-FF outputs). Bit-exact: regp (two D-FFs),
    # regmix (comb + registered on one chip), regfb (register feedback Q1<-Q0),
    # reg20 (the same on the 20V8). Functional: cnt3 (a 3-bit up-counter — register
    # feedback + multi-term next-state; abc may pick a different polarity).
    for t in regp regmix regfb; do
        python3 front.py --top $t test/$t.v -o build >/dev/null
        python3 assemble.py build/$t.json test/$t.pins --top $t \
            --device GAL16V8 --sig $(echo $t | tr a-z A-Z) --diff oracle/$t.jed || ORACLE_FAIL=1
    done
    python3 front.py --top reg20 test/reg20.v -o build >/dev/null
    python3 assemble.py build/reg20.json test/reg20.pins --top reg20 \
        --device GAL20V8 --sig REG20 --diff oracle/reg20.jed || ORACLE_FAIL=1
    python3 front.py --top cnt3 test/cnt3.v -o build >/dev/null
    python3 assemble.py build/cnt3.json test/cnt3.pins --top cnt3 \
        --device GAL16V8 -o build/cnt3.jed >/dev/null
    python3 verify.py build/cnt3.jed --jed oracle/cnt3.jed --device GAL16V8 || ORACLE_FAIL=1

    # demux_latch: a 1-to-4 addressable latch (sel picks which reg captures d, the
    # rest hold). Exercises clock-enable folding (dffunmap) into a Q-feedback hold.
    # No GALasm oracle -- verified jed-vs-RTL over inputs + the fed-back Q pins.
    python3 front.py --top demux_latch test/demux_latch.v -o build >/dev/null
    python3 assemble.py build/demux_latch.json test/demux_latch.pins --top demux_latch \
        --device GAL16V8 -o build/demux_latch.jed >/dev/null
    python3 verify.py build/demux_latch.jed --json build/demux_latch.json \
        --pins test/demux_latch.pins --top demux_latch --device GAL16V8 || ORACLE_FAIL=1

    # cntr: 4-bit counter + async reset on the 22V10 -- the first design with a
    # real multi-term next-state cone over fed-back Q pins (1/2/3/4 PT of carry),
    # as opposed to the single-literal D of reg22/arst/aset. No GALasm oracle;
    # verified jed-vs-RTL. The reset is what makes it vector-testable (test/cntr.v).
    python3 front.py --top cntr test/cntr.v -o build >/dev/null
    python3 assemble.py build/cntr.json test/cntr.pins --top cntr \
        --device GAL22V10 -o build/cntr.jed >/dev/null
    python3 verify.py build/cntr.jed --json build/cntr.json \
        --pins test/cntr.pins --top cntr --device GAL22V10 || ORACLE_FAIL=1

    # parity5: 5-input parity on pin 18 (OLMC 4) = 16/16 PT, the widest cover the
    # part can hold. toolcov_check.py already asserts the PT count and the overflow
    # reject; this checks the full cover is FUNCTIONALLY right, which a row count
    # cannot. No GALasm oracle.
    python3 front.py --top parity5 test/parity5.v -o build >/dev/null
    python3 assemble.py build/parity5.json test/parity5.pins --top parity5 \
        --device GAL22V10 -o build/parity5.jed >/dev/null
    python3 verify.py build/parity5.jed --json build/parity5.json \
        --pins test/parity5.pins --top parity5 --device GAL22V10 || ORACLE_FAIL=1

    # fbex22: a true bidirectional `io` pin on the 22V10 -- the device drives the
    # pad when oen=1 and releases it otherwise, and y reads the PAD back either
    # way. The 16V8 sibling (fbex) is bit-exact vs GALasm; this one has no oracle
    # and is checked jed-vs-RTL.
    python3 front.py --top fbex22 test/fbex22.v -o build >/dev/null 2>&1
    python3 assemble.py build/fbex22.json test/fbex22.pins --top fbex22 \
        --device GAL22V10 -o build/fbex22.jed >/dev/null
    python3 verify.py build/fbex22.jed --json build/fbex22.json \
        --pins test/fbex22.pins --top fbex22 --device GAL22V10 || ORACLE_FAIL=1

    [ "$ORACLE_FAIL" -eq 0 ] || { echo "ORACLE VALIDATION FAILED"; exit 1; }
    echo "oracle validation: OK  (GAL22V10 + GAL16V8 + GAL20V8)"
)

echo
# The oracle-free gates. Kept separate on purpose: when GALasm goes away this
# file goes with it, and test/gates.sh is what remains.
bash "$GAL/test/gates.sh"
