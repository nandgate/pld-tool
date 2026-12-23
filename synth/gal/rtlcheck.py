#!/usr/bin/env python3
"""The socket test's vectors, checked against the RTL.

logicic.py takes its expectations from the assembler's model of the design, the
same model the fuse map is built from, so a mistake in that model passes both.
This plays the vector file at the RTL in iverilog, one vector at a time as the
programmer plays it at the part:

- drive every input the vector drives, and every `io` pin it drives (0 or 1);
- release every `io` pin it senses (L, H, X or Z);
- pulse the clock where the vector says C;
- compare every L, H and Z the vector expects with what the RTL holds.

X is not compared: it is the vectors saying the state is not known.

    python3 rtlcheck.py build/<top>.logicic.xml <top>.pins \\
        --json build/sop/<top>.json --top <top> <top>.v [more.v ...]

The JSON is read for the top's port names, directions and widths only. Exit 1 on
any disagreement, naming the vector, the pin and both values.
"""

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assemble

EXPECT = {"L": "0", "H": "1", "Z": "z"}


def load_vectors(path):
    """[(id, [token per pin, pin 1 first])]."""
    text = Path(path).read_text()
    vecs = [(m.group(1), m.group(2).split())
            for m in re.finditer(r'<vector id="(\w+)">([^<]*)</vector>', text)]
    if not vecs:
        sys.exit(f"rtlcheck: no vectors in {path}")
    return vecs


def split_label(sig):
    """'d[3]' -> ('d', 3); 'q' -> ('q', None)."""
    m = re.fullmatch(r"(.+)\[(\d+)\]", sig)
    return (m.group(1), int(m.group(2))) if m else (sig, None)


def testbench(top, ports, pins, vectors):
    """The testbench source, and the order of the pins it prints."""
    width = {pn: len(p["bits"]) for pn, p in ports.items()}
    lines = ["`timescale 1ns/1ps", "module rtlcheck_tb;"]
    for pn, p in ports.items():
        w = width[pn]
        rng = f"[{w - 1}:0] " if w > 1 else ""
        if p["direction"] == "input":
            # Unknown until the first vector drives it, as on a part whose earlier
            # state nobody knows: that first drive is then an edge either way, so
            # an edge-written reset (`negedge rstn`) fires as the level-sensitive
            # AR term does.
            lines.append(f"    reg {rng}{pn} = {w}'bx;")
        elif p["direction"] == "output":
            lines.append(f"    wire {rng}{pn};")
        else:                                      # inout: the tester drives or lets go
            lines.append(f"    wire {rng}{pn};")
            lines.append(f"    reg {rng}{pn}__drv = 0, {pn}__en = 0;")
            for k in range(w):
                bit = f"[{k}]" if w > 1 else ""
                lines.append(f"    assign {pn}{bit} = {pn}__en{bit} ? "
                             f"{pn}__drv{bit} : 1'bz;")
    conns = ", ".join(f".{pn}({pn})" for pn in ports)
    lines.append(f"    {top} dut ({conns});")

    def ref(sig):
        pn, k = split_label(sig)
        if pn not in ports:
            sys.exit(f"rtlcheck: {sig!r} in the pin file is not a port of {top}")
        if k is not None and width[pn] > 1:
            return pn, f"[{k}]"
        return pn, ""

    shown = sorted((pin, sig) for sig, (pin, role) in pins.items() if role != "clk")
    clk = [(pin, sig) for sig, (pin, role) in pins.items() if role == "clk"]
    fmt = " ".join("%b" for _ in shown)
    args = ", ".join("".join(ref(sig)) for _, sig in shown)
    lines.append("    initial begin")
    for vid, toks in vectors:
        for pin, sig in sorted((pin, sig) for sig, (pin, role) in pins.items()):
            tok = toks[pin - 1]
            pn, bit = ref(sig)
            role = pins[sig][1]
            if role == "io":
                if tok in "01":
                    lines.append(f"        {pn}__drv{bit} = 1'b{tok}; {pn}__en{bit} = 1;")
                else:
                    lines.append(f"        {pn}__en{bit} = 0;")
            elif role in ("in", "clk") and tok in "01":
                lines.append(f"        {pn}{bit} = 1'b{tok};")
        lines.append("        #100;")
        for pin, sig in clk:
            if toks[pin - 1] == "C":
                pn, bit = ref(sig)
                lines.append(f"        {pn}{bit} = 1; #100 {pn}{bit} = 0; #100;")
        if shown:
            lines.append(f'        $display("V{vid} {fmt}", {args});')
    lines += ["        $finish;", "    end", "endmodule", ""]
    return "\n".join(lines), shown


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("xml")
    ap.add_argument("pins")
    ap.add_argument("--json", required=True)
    ap.add_argument("--top", required=True)
    ap.add_argument("rtl", nargs="+")
    a = ap.parse_args()

    pins = assemble.parse_pins(a.pins)
    ports = assemble.load_module(a.json, a.top)["ports"]
    vectors = load_vectors(a.xml)
    src, shown = testbench(a.top, ports, pins, vectors)

    with tempfile.TemporaryDirectory() as tmp:
        tb = Path(tmp) / "rtlcheck_tb.v"
        tb.write_text(src)
        incs = sorted({f"-I{Path(f).resolve().parent}" for f in a.rtl})
        comp = subprocess.run(["iverilog", "-g2012", *incs, "-o",
                               str(Path(tmp) / "tb.vvp"), str(tb), *a.rtl],
                              capture_output=True, text=True)
        if comp.returncode:
            sys.exit(f"rtlcheck: iverilog failed:\n{comp.stdout}{comp.stderr}")
        run = subprocess.run(["vvp", "-n", str(Path(tmp) / "tb.vvp")],
                             capture_output=True, text=True)
    got = {}
    for line in run.stdout.splitlines():
        if line.startswith("V"):
            f = line.split()
            got[f[0][1:]] = f[1:]

    bad = 0
    for vid, toks in vectors:
        vals = got.get(vid)
        if vals is None:
            sys.exit(f"rtlcheck: the simulation printed nothing for vector {vid}")
        for (pin, sig), v in zip(shown, vals):
            want = EXPECT.get(toks[pin - 1])
            if want is not None and v.lower() != want:
                bad += 1
                print(f"rtlcheck: vector {vid} pin {pin} ({sig}): the vectors "
                      f"expect {toks[pin - 1]}, the RTL gives {v}")
    if bad:
        sys.exit(f"rtlcheck: {a.xml}: {bad} expectation(s) disagree with the RTL")
    print(f"rtlcheck: {len(vectors)} vectors agree with the RTL")


if __name__ == "__main__":
    main()
