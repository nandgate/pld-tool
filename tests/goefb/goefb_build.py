"""goefb's probe bitstreams: the fitted goefb with GOE1 driven from a macrocell.

The RTL gives the four tri-state pads a
placeholder enable (the OE pin) so the packer accepts them. This rewrites each
pad's `oe_mux` to GOE1 and GOE1's source to MC11_FB -- EN = A|B, the macrocell
behind DIP 7 -- and writes it twice: `GOE1.invert` off (the probe) and on (its
mutation: every output wrong on every vector).

Container (prjbureau's database), after `make atf-fit`:
    docker exec yosys-dev bash -lc 'cd /share/tests/goefb && python3 goefb_build.py'
writes build/goefb_off.{jed,svf} and build/goefb_on.{jed,svf}. Then on the host:
    make program SVF=build/goefb_off.svf
    python3 goefb_vectors.py && minipro -p GOEFB -T --logicic build/goefb.probe.xml
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "synth" / "atf-fit"))
import model, jesd, assemble                               # noqa: E402

BUILD = HERE / "build"
dev = model.Device("ATF1504AS"); d = dev._d


def field(f, spec):
    v = 0
    for i, x in enumerate(spec["fuses"]): v |= (f[x] & 1) << i
    return {n: k for k, n in spec["values"].items()}.get(v, "?%d" % v)


for inv, name in (("off", "goefb_off"), ("on", "goefb_on")):
    fuses, _ = jesd.read_jed((BUILD / "goefb.atf-fit.jed").read_bytes())
    for mc in ("MC14", "MC17", "MC46", "MC52"):
        assemble.set_mc_field(fuses, dev, mc, "oe_mux", "GOE1")
    assemble.set_global_field(fuses, dev, "GOE1", "mux", "MC11_FB")
    assemble.set_global_field(fuses, dev, "GOE1", "invert", inv)
    p = BUILD / f"{name}.jed"
    p.write_text(jesd.write_jed(fuses, device="ATF1504AS",
                                design_spec=f"GOE1=MC11_FB invert={inv}"))
    subprocess.run(["pb", "fuseconv", "-d", "ATF1504AS", str(p),
                    str(p.with_suffix(".svf"))], check=True)
    fu, _ = jesd.read_jed(p.read_bytes())
    print(name, "GOE1.mux =", field(fu, d["globals"]["GOE1"]["mux"]),
          "invert =", field(fu, d["globals"]["GOE1"]["invert"]),
          "Y oe_mux =", [field(fu, d["macrocells"][m]["oe_mux"]) for m in ("MC14", "MC17", "MC46", "MC52")])
