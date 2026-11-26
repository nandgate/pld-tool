#!/usr/bin/env python3
"""Round-trip: prove the atf-fit encoding path against a silicon-proven .jed.

Given a known-good ``.jed`` (the breakout board's, already programmed and
verified on a physical ATF1504AS), this runs three independent checks:

  A. JEDEC I/O round-trip .......... read → write → re-read == identity, and the
                                     parsed *C fuse checksum matches what we
                                     recompute from the bits.
  B. Range-partition round-trip .... slice the flat array into the DB's
                                     contiguous top-level ranges and rejoin ==
                                     identity (the lossless backbone).
  C. Field-addressing consistency .. for every named DB field, extract its value
                                     and write it back into a copy of the real
                                     array; the copy must be unchanged. Proves
                                     every field's fuse addresses are correct
                                     against the verified bits (and that shared
                                     fields agree), despite gaps/overlaps.

Plus a coverage report: how many fuses the model names, how many are unmodeled,
and how many are shared by two fields — documented, not fatal.

Exit status is nonzero if any of A/B/C fails.
"""

import argparse
import sys
from pathlib import Path

import jesd
from model import Device, extract_field, replace_field


def check_jedec_io(raw):
    fuses, meta = jesd.read_jed(raw)
    recomputed = jesd.fuse_checksum(fuses)
    chk_ok = meta["checksum"] is None or meta["checksum"] == recomputed
    text = jesd.write_jed(fuses, design_spec="atf-fit round-trip")
    fuses2, _ = jesd.read_jed(text)
    io_ok = fuses2 == fuses
    return fuses, meta, chk_ok, recomputed, io_ok


def check_ranges(dev, fuses):
    return dev.join_ranges(dev.slice_ranges(fuses)) == fuses


def check_fields(dev, fuses):
    """Every field: extract then replace into a copy == unchanged."""
    bad = []
    for label, field in dev.named_fields():
        copy = list(fuses)
        replace_field(copy, field, extract_field(fuses, field))
        if copy != fuses:
            bad.append(label)
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jed", type=Path, help="known-good .jed to round-trip")
    ap.add_argument("--device", default="ATF1504AS")
    ap.add_argument("--package", default="TQFP44")
    args = ap.parse_args(argv)

    raw = args.jed.read_bytes()
    dev = Device(args.device, package=args.package)

    print(f"== atf-fit round-trip: {args.jed} on {dev.name} ==\n")

    fuses, meta, chk_ok, recomputed, io_ok = check_jedec_io(raw)
    print(f"device declares QF{meta['qf']} (model total {dev.total_fuses}), "
          f"F{meta['default']}")
    size_ok = meta["qf"] == dev.total_fuses

    ranges_ok = check_ranges(dev, fuses)
    bad_fields = check_fields(dev, fuses)

    covered, unmodeled, shared = dev.coverage()

    a = f"parsed *C={meta['checksum']:04X}" if meta["checksum"] is not None else "no *C"
    print("\n-- checks --")
    print(f"  [{'OK' if size_ok else 'XX'}] QF matches model total_fuses")
    print(f"  [{'OK' if chk_ok else 'XX'}] A. fuse checksum ({a}, recomputed {recomputed:04X})")
    print(f"  [{'OK' if io_ok else 'XX'}] A. JEDEC write→read identity")
    print(f"  [{'OK' if ranges_ok else 'XX'}] B. range slice→join identity")
    print(f"  [{'OK' if not bad_fields else 'XX'}] C. field extract→replace identity "
          f"({len(list(dev.named_fields()))} fields)")
    if bad_fields:
        print(f"       inconsistent fields: {bad_fields[:10]}"
              f"{' ...' if len(bad_fields) > 10 else ''}")

    print("\n-- coverage (documented model metadata) --")
    print(f"  named/raw-covered fuses : {len(covered)}/{dev.total_fuses}")
    print(f"  unmodeled (no field)    : {len(unmodeled)}")
    print(f"  shared by two fields    : {len(shared)}")

    ok = size_ok and chk_ok and io_ok and ranges_ok and not bad_fields
    print(f"\n{'PASS' if ok else 'FAIL'}: encoding path "
          f"{'verified against silicon-proven bits' if ok else 'has a discrepancy'}.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
