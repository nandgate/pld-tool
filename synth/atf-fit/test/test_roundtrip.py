#!/usr/bin/env python3
"""Gate: the encoding path round-trips a real breakout_test bitstream.

Dependency-free (bare stdlib), host-runnable — no container, no pytest. Run:

    python3 test/test_roundtrip.py

The reference is ``designs/breakout_test/breakout_test.atf-fit.jed``, a
committed bitstream the open flow produced for breakout_test. Any real fitter
bitstream serves for validating jesd/model's encoding path. Our writer emits no
``*C`` field, so the recomputed checksum pins the fixture's content.

Exits nonzero on any failure.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import jesd                                  # noqa: E402
from model import Device, extract_field, replace_field  # noqa: E402
import roundtrip                             # noqa: E402

KNOWN_GOOD = ROOT / "designs" / "breakout_test" / "breakout_test.atf-fit.jed"

# Fuse checksum of the committed fixture. A change here means the file changed.
EXPECTED_CHECKSUM = 0xDB77
EXPECTED_QF = 34192


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    assert KNOWN_GOOD.exists(), f"missing known-good jed: {KNOWN_GOOD}"
    raw = KNOWN_GOOD.read_bytes()
    dev = Device("ATF1504AS")
    ok = True

    print("A. JEDEC I/O")
    fuses, meta = jesd.read_jed(raw)
    ok &= check(meta["qf"] == EXPECTED_QF, f"QF{meta['qf']} == {EXPECTED_QF}")
    ok &= check(meta["qf"] == dev.total_fuses, "QF == model total_fuses")
    recomputed = jesd.fuse_checksum(fuses)
    ok &= check(recomputed == EXPECTED_CHECKSUM,
                f"fuse checksum {recomputed:04X} == {EXPECTED_CHECKSUM:04X}")
    fuses2, _ = jesd.read_jed(jesd.write_jed(fuses))
    ok &= check(fuses2 == fuses, "write -> read identity")

    print("B. range partition")
    ok &= check(dev.join_ranges(dev.slice_ranges(fuses)) == fuses,
                "slice -> join identity")

    print("C. field addressing")
    bad = []
    for label, field in dev.named_fields():
        copy = list(fuses)
        replace_field(copy, field, extract_field(fuses, field))
        if copy != fuses:
            bad.append(label)
    ok &= check(not bad, f"extract -> replace identity for all "
                         f"{len(list(dev.named_fields()))} fields")
    if bad:
        print(f"       inconsistent: {bad[:10]}")

    print("D. coverage is as documented")
    # Vendored-database baseline was 397 unmodeled / 191 shared. model._DB_PATCHES
    # then names MC46's five reconstructed fuses (see test_mc46.py), moving five
    # out of "unmodeled" and adding one "shared" (its o_mux/dfast_mux alias).
    covered, unmodeled, shared = dev.coverage()
    ok &= check(len(unmodeled) == 392, f"unmodeled fuses == 397-5 == 392 (got {len(unmodeled)})")
    ok &= check(len(shared) == 192, f"shared fuses == 191+1 == 192 (got {len(shared)})")

    # E: the full CLI agrees (belt and suspenders).
    print("E. roundtrip.py CLI")
    ok &= check(roundtrip.main([str(KNOWN_GOOD)]) == 0, "CLI exits 0")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
