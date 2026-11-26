#!/usr/bin/env python3
"""Mutation sweep over the GAL22V10 path. A mutation that SURVIVES the full gate
names an untested code path -- that is the whole point. Restores every file."""
import subprocess, sys, shutil
from pathlib import Path

GAL = Path(__file__).resolve().parent.parent
D = GAL / "devices" / "gal22v10.py"
V = GAL / "devices" / "gal16v8.py"
W = GAL / "devices" / "_galv8.py"
A = GAL / "assemble.py"

# (label, file, old, new) -- each a plausible single-point error
MUTS = [
 ("config_index reversal dropped", D,
  "return NUM_OLMCS - 1 - olmc_i", "return olmc_i"),
 ("ac1(S1) registered bit flipped", D,
  "fuses[CONFIG_BASE + 2 * ci + 1] = 0 if registered else 1",
  "fuses[CONFIG_BASE + 2 * ci + 1] = 1 if registered else 0"),
 ("AR_ROW moved 0 -> 131", D, "AR_ROW = 0", "AR_ROW = 131"),
 ("SP_ROW moved 131 -> 130", D, "SP_ROW = 131", "SP_ROW = 130"),
 ("OLMC_START_ROW[7] 21 -> 22", D,
  "OLMC_START_ROW = [122, 111, 98, 83, 66, 49, 34, 21, 10, 1]",
  "OLMC_START_ROW = [122, 111, 98, 83, 66, 49, 34, 22, 10, 1]"),
 ("OLMC_SIZE[5] 17 -> 15 (budget)", D,
  "OLMC_SIZE = [9, 11, 13, 15, 17, 17, 15, 13, 11, 9]",
  "OLMC_SIZE = [9, 11, 13, 15, 17, 15, 15, 13, 11, 9]"),
 ("PIN_TO_COL pin13 42 -> 40", D,
  "    42, 38, 34, 30, 26, 22, 18, 14, 10, 6, 2, None,",
  "    40, 38, 34, 30, 26, 22, 18, 14, 10, 6, 2, None,"),
 ("REGISTERED_FEEDBACK_INVERTED off", D,
  "REGISTERED_FEEDBACK_INVERTED = True", "REGISTERED_FEEDBACK_INVERTED = False"),
 ("encode_ar never writes the AR row", D,
  "def encode_ar(fuses, term):\n    \"\"\"", "def encode_ar(fuses, term):\n    term = None\n    \"\"\""),
 ("encode_sp never writes the SP row", D,
  "def encode_sp(fuses, term):\n    \"\"\"", "def encode_sp(fuses, term):\n    term = None\n    \"\"\""),
 ("OE row skipped (always-enabled)", D,
  "    _write_row(fuses, start, oe_term)", "    _write_row(fuses, start, None)"),
 ("async-set: !D complement dropped", A,
  "            terms = _complement_terms(label, terms)", "            pass"),
 ("async-set: polarity not forced", A,
  "        inverted = True\n    return Out(", "        inverted = inverted\n    return Out("),
 ("complement absorption disabled", A,
  "        products = _absorb(list(grown))", "        products = list(grown)"),

 # --- GAL16V8 / _galv8: the chip-wide SYN/AC0 mode scheme the 22V10 has no
 # equivalent of, plus the REVERSED OLMC->pin map (OLMC i sits on pin 19-i).
 ("V8 OLMC<-pin reversal dropped", W,
  "        return d.LAST_OLMC_PIN - pin", "        return pin - d.FIRST_OLMC_PIN"),
 ("V8 XOR_BASE 2048 -> 2049", V, "XOR_BASE = 2048", "XOR_BASE = 2049"),
 ("V8 AC1_BASE 2120 -> 2121", V, "AC1_BASE = 2120", "AC1_BASE = 2121"),
 ("V8 PT_BASE 2128 -> 2129", V, "PT_BASE = 2128", "PT_BASE = 2129"),
 ("V8 SYN/AC0 fuses swapped", V,
  "SYN_FUSE = 2192\nAC0_FUSE = 2193", "SYN_FUSE = 2193\nAC0_FUSE = 2192"),
 ("V8 register feedback col 2 -> 6", V, "REG_FB_COL0 = 2", "REG_FB_COL0 = 6"),
]

def gate():
    r = subprocess.run(["bash", "oracle/build_oracle.sh"], cwd=str(GAL),
                       capture_output=True, text=True)
    return r.returncode == 0 and "FAIL" not in r.stdout

orig = {f: f.read_text() for f in (D, V, W, A)}
survived = []
try:
    for label, f, old, new in MUTS:
        src = orig[f]
        if old not in src:
            print(f"  SKIP (pattern not found): {label}"); continue
        f.write_text(src.replace(old, new, 1))
        ok = gate()
        f.write_text(orig[f])
        print(f"  {'SURVIVED  <-- untested' if ok else 'killed':<24} {label}")
        if ok:
            survived.append(label)
finally:
    for f, s in orig.items():
        f.write_text(s)
print(f"\n{len(survived)} survived of {len(MUTS)}")
for s in survived:
    print(f"  * {s}")
