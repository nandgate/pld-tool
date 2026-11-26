"""goefb's probe vectors, for the bitstream goefb_build.py patches. Host, stdlib
only:
    python3 goefb_vectors.py && minipro -p GOEFB -T --logicic build/goefb.probe.xml

The expectation is the PATCH's, not the RTL's: the pads follow GOE1 = EN = A|B,
and the OE pin -- the RTL's placeholder enable -- no longer does anything, so
both of its values are played. `make test` checks the unpatched fit instead.
"""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "synth" / "atf15xx"))
import pinsfile, logicic
spec = pinsfile.load(HERE / "goefb.pins")
slots = logicic.parse_board()
dip_of = {s.tqfp: d for d, s in slots.items() if s.kind == "io"}
DIP = {r.signal: dip_of[r.pin] for r in spec.rows}
REPEAT = 20
vecs = []
for oe in (0, 1):
    for a in (0, 1):
        for b in (0, 1):
            en = a | b                              # the computed enable
            outs = None if en == 0 else {"Y0": a, "Y1": b, "Y2": a & b, "Y3": a | b}
            for _ in range(REPEAT):
                tok = {}
                for dd, s in slots.items():
                    if s.kind == "gnd": tok[dd] = "G"
                    elif s.kind == "vcc": tok[dd] = "V"
                    elif s.kind == "osc": tok[dd] = "X"
                    elif any(j in s.label for j in logicic.JTAG_SIGNALS): tok[dd] = "X"
                    else: tok[dd] = "0"
                for sig, v in (("OE", oe), ("A", a), ("B", b)): tok[DIP[sig]] = str(v)
                tok[DIP["EN"]] = "H" if en else "L"          # plain output, always driven
                for sig in ("Y0", "Y1", "Y2", "Y3"):
                    tok[DIP[sig]] = "Z" if outs is None else ("H" if outs[sig] else "L")
                vecs.append(" ".join(tok[dd] for dd in range(1, 41)))
xml = ['<?xml version="1.0" encoding="utf-8"?>', "<logicic>", '  <database type="LOGIC">',
       '    <manufacturer name="synth/atf15xx">',
       '      <ic name="GOEFB" type="5" voltage="5V" pins="40">']
xml += [f'        <vector id="{i:05d}"> {v} </vector>' for i, v in enumerate(vecs)]
xml += ["      </ic>", "    </manufacturer>", "  </database>", "</logicic>"]
(HERE / "build/goefb.probe.xml").write_text("\n".join(xml) + "\n")
print(f"{len(vecs)} vectors; Z expected on the 2 rows where A|B == 0 (x2 OE values)")
print("  pads:", DIP)
