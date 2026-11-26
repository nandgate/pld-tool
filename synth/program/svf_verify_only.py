#!/usr/bin/env python3
"""Derive a VERIFY-ONLY SVF from a full ATF15xx program-and-verify SVF.

The SVF that ``pb fuseconv`` emits for any ATF15xx device is a single stream:

    preamble        TAP reset, IDCODE check, ISC enable
    ISC erase
    216x  ISC program word     <- WRITES the fuse array
    216x  ISC verify word      <- READS it back, compares TDO under MASK
    ISC disable

This tool keeps the preamble + the entire verify region + ISC disable, and
drops the erase and program-word blocks. The result programs nothing: replayed
against a device it only shifts the stored fuses out and compares them to the
expected values, so a mismatch makes OpenOCD's ``svf`` command fail. That gives
a pass/fail "does this device already hold this design?" check that never
erases or (re)writes a single fuse.

Design-independent: it keys off the ``// ISC ...`` comment markers that fuseconv
emits for every ATF15xx part, so it works on any project's ``.svf`` unchanged.

Usage:
    svf_verify_only.py <full.svf> <verify-only.svf>
"""
import sys

ERASE   = "// ISC erase"
VERIFY  = "// ISC verify word"
UNKNOWN = "// ISC unknown"


def main(argv):
    if len(argv) != 3:
        sys.stderr.write("usage: %s <full.svf> <verify-only.svf>\n" % argv[0])
        return 2

    src, dst = argv[1], argv[2]
    with open(src) as f:
        lines = f.readlines()

    def first(marker):
        for i, ln in enumerate(lines):
            if ln.startswith(marker):
                return i
        return -1

    erase_i = first(ERASE)
    verify_i = first(VERIFY)
    if erase_i < 0 or verify_i < 0:
        sys.stderr.write(
            "error: %s is not a recognised ATF15xx program+verify SVF "
            "(missing '%s' / '%s' markers).\n" % (src, ERASE, VERIFY))
        return 1

    # Back up from the first verify word to its own setup block so the first
    # verify word keeps the same per-word preamble every later one already has.
    start = verify_i
    while start > 0 and not lines[start].startswith(UNKNOWN):
        start -= 1

    # preamble (through ISC enable) + verify region + ISC disable, verbatim.
    kept = lines[:erase_i] + lines[start:]

    with open(dst, "w") as f:
        f.writelines(kept)

    n_verify = sum(1 for ln in kept if ln.startswith(VERIFY))
    sys.stderr.write(
        "verify-only SVF: %s -> %s  (%d verify words; erase + program dropped)\n"
        % (src, dst, n_verify))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
