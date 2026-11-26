"""JESD3 (``.jed``) fuse-map read/write — pure stdlib, platform-neutral.

The whole atf-fit flow must run natively on macOS, Linux, and Windows with
nothing but a Python interpreter (see synth/FITTER_ROADMAP.md §2.1). This module
therefore:

  * works on raw ``bytes`` with an explicit ``latin-1`` codec and never relies
    on the host's newline translation — JEDEC and ``.pin`` files
    taught us that lesson (CRLF matters, OS-dependent text mode does not);
  * implements only the JESD3-C fields our fitter emits/consumes
    (``QF``/``F``/``L``/``C`` plus ignored ``QP``/``NOTE``/design-spec), which is
    all the Atmel fitter and our assembler produce.

The fuse checksum matches the algorithm already proven bit-exact against the
GALasm oracle in synth/gal/assemble.py.
"""

import re

__all__ = ["read_jed", "write_jed", "fuse_checksum", "JEDError"]


class JEDError(Exception):
    pass


def fuse_checksum(fuses):
    """16-bit sum of the fuse array packed 8/byte, LSB-first (JESD3 *C)."""
    s = byte = 0
    for k, b in enumerate(fuses):
        if b:
            byte |= 1 << (k % 8)
        if k % 8 == 7:
            s = (s + byte) & 0xFFFF
            byte = 0
    return (s + byte) & 0xFFFF


def _strip_frame(data: bytes) -> bytes:
    """Return the bytes between STX (0x02) and ETX (0x03), tolerating either
    being absent (some tools omit the design-spec framing)."""
    stx = data.find(b"\x02")
    etx = data.find(b"\x03")
    start = stx + 1 if stx >= 0 else 0
    end = etx if etx >= 0 else len(data)
    return data[start:end]


_ID_RE = re.compile(r"^([A-Z]+)(.*)$", re.S)
_L_RE = re.compile(r"^(\d+)\s*([01\s]*)$", re.S)


def read_jed(data):
    """Parse ``.jed`` content into ``(fuses, meta)``.

    ``data`` may be ``bytes`` or ``str``. ``fuses`` is a ``list[int]`` of 0/1 of
    length ``QF``. ``meta`` carries ``qf``, ``default`` (F value), ``checksum``
    (parsed ``*C`` value or ``None``), and ``design_spec`` (leading free text).
    """
    if isinstance(data, str):
        data = data.encode("latin-1")
    body = _strip_frame(data).decode("latin-1")

    fields = body.split("*")
    design_spec = fields[0].strip()

    qf = None
    default = 0
    checksum = None
    # Collect L-fields first; QF/F may legally appear before or after, so we
    # resolve the array size before applying runs.
    runs = []
    for raw in fields[1:]:
        tok = raw.strip()
        if not tok:
            continue
        m = _ID_RE.match(tok)
        if not m:
            continue
        ident, rest = m.group(1), m.group(2)
        if ident == "QF":
            qf = int(rest)
        elif ident == "F":
            default = int(rest.strip() or "0")
        elif ident == "C":
            checksum = int(rest.strip(), 16)
        elif ident == "L":
            lm = _L_RE.match(rest.strip())
            if not lm:
                raise JEDError(f"malformed L field: {tok[:40]!r}")
            addr = int(lm.group(1))
            bits = re.sub(r"\s", "", lm.group(2))
            runs.append((addr, bits))
        # QP, NOTE, N, G, X, ... : ignored on read.

    if qf is None:
        raise JEDError("no QF field: cannot size the fuse array")

    fuses = [default] * qf
    for addr, bits in runs:
        if addr + len(bits) > qf:
            raise JEDError(f"L{addr} run of {len(bits)} bits overruns QF{qf}")
        for off, ch in enumerate(bits):
            fuses[addr + off] = int(ch)

    meta = {
        "qf": qf,
        "default": default,
        "checksum": checksum,
        "design_spec": design_spec,
    }
    return fuses, meta


def write_jed(fuses, *, design_spec="atf-fit", device=None, cols=40,
              newline="\r\n", security=False):
    """Serialize a fuse array to ``.jed`` text (``str``).

    Emits STX-framed design spec, ``QF``/``F0``, one ``L`` run per contiguous
    block of set fuses (default state 0 is elided), the ``*C`` fuse checksum, and
    ETX + transmission checksum. Default ``newline`` is CRLF, the JEDEC tooling
    convention; the caller must write the result in binary (or with
    ``newline=""``) so it is not re-translated.
    """
    lines = ["\x02" + design_spec]
    if device:
        lines.append(f"Device: {device}")
    lines.append("*")
    # The security fuse is NOT one of the QF34192 fuses — it is the JEDEC `G`
    # field: security adds exactly `G1` to this line. A programmer
    # reads G and blows the protection bit after programming; nothing in the fuse
    # array records it, which is why a fuse-array diff sees no difference.
    lines.append(f"QF{len(fuses)}* F0*" + (" G1*" if security else ""))

    # One L run per maximal contiguous block of set fuses.
    i, n = 0, len(fuses)
    while i < n:
        if not fuses[i]:
            i += 1
            continue
        j = i
        while j < n and fuses[j]:
            j += 1
        run = "".join(str(b) for b in fuses[i:j])
        # One self-contained, *-terminated L field per chunk (unambiguous to
        # re-parse; JESD3 also allows a single addressed run continued across
        # lines, but per-chunk addressing avoids continuation edge cases).
        for off in range(0, len(run), cols):
            addr = i + off
            lines.append(f"L{addr:05d} {run[off:off + cols]}*")
        i = j

    lines.append(f"C{fuse_checksum(fuses):04X}*")
    body = newline.join(lines)
    # Transmission checksum 0000 = "not computed", the JESD3-sanctioned sentinel
    # that parsers skip (jesd3 _on_end returns early on 0x0000). The fuse checksum
    # (*C) is the integrity
    # check that matters. Avoids depending on a lexer's byte-accumulation quirk.
    return body + "\x030000" + newline
