#!/usr/bin/env python3
"""SOP front end for the GAL flow.

Synthesizes a Verilog design to a per-output sum-of-products netlist
(`<top>.json`) via Yosys, and reports each output's product-term count -- the
quantity that later has to fit a GAL/PAL macrocell's PT budget.

Combinational and registered logic are both supported. The register
is a rising-edge D-flip-flop on one global clock; a GAL22V10 also has a global
async reset or set of either polarity (-> AR) and sync preset ($_SDFF_PP1_ -> SP).
check_sequential accepts exactly those flop shapes (device-neutrally) and rejects
everything else (latch, SR, memory, a second clock) with a clear error; whether a given
reset/preset actually maps is the device's call, made downstream in assemble.py.

Platform-neutral: pure Python + a portable Yosys --
native `yosys` on PATH, or pip-installable `yowasp-yosys`, or `$YOSYS`. No
Docker assumption, no POSIX-shell assumption; paths handled with pathlib.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYNTH_SCRIPT = HERE / "synth_sop.ys"

# Sequential/memory cell type prefixes that a GAL cannot implement. The
# exceptions are the flop shapes in ACCEPTED_DFFS, handled explicitly in
# check_sequential; synth_sop.ys folds clock-enables and sync resets into the D
# cone, so anything matching these prefixes that still survives is a latch, async
# SET, SR, or memory the part genuinely can't map.
SEQ_PREFIXES = (
    "$dff", "$adff", "$sdff", "$aldff", "$dffsr", "$dffe",
    "$dlatch", "$adlatch", "$dlatchsr", "$sr", "$mem", "$ff",
    "$_DFF", "$_DFFE", "$_DFFSR", "$_SDFF", "$_ALDFF",
    "$_DLATCH", "$_SR", "$_FF",
)


def find_yosys():
    """Resolve a Yosys invocation, preferring a pip-installable, OS-neutral one.
    Override with $YOSYS (may contain args, e.g. 'python -m yowasp_yosys')."""
    env = os.environ.get("YOSYS")
    if env:
        return env.split()
    for cand in ("yowasp-yosys", "yosys"):
        if shutil.which(cand):
            return [cand]
    sys.exit("front.py: no Yosys found. Install one of:\n"
             "  - native yosys on PATH\n"
             "  - pip install yowasp-yosys\n"
             "  - or set $YOSYS to the command to run")


def synth(top, sources, outdir):
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / f"{top}.json"
    reads = "; ".join(f"read_verilog {Path(s).as_posix()}" for s in sources)
    # One ordered command stream: read -> elaborate -> shared SOP body -> write.
    # The shared body is pulled in with `script` (NOT a positional file, which
    # yosys would run before the -p reads, i.e. on an empty design).
    flow = (f"{reads}; hierarchy -top {top}; "
            f"script {SYNTH_SCRIPT.as_posix()}; "
            f"write_json {json_path.as_posix()}")
    argv = find_yosys() + ["-q", "-p", flow]
    proc = subprocess.run(argv)
    if proc.returncode != 0:
        sys.exit(f"front.py: yosys failed (exit {proc.returncode})")
    return json_path


def load_module(json_path, top):
    data = json.loads(Path(json_path).read_text())
    mods = data.get("modules", {})
    if top not in mods:
        sys.exit(f"front.py: module {top!r} not in {json_path}")
    return mods[top]


# Rising-edge D-flip-flops a GAL register macrocell can be: a plain D-FF, and
# (only on a part with the matching global term, e.g. the GAL22V10) a D-FF with an
# active-high async reset-to-0 (-> AR), an active-high async SET-to-1 (also -> AR,
# via an active-low macrocell that stores !Q; see Out.async_set in assemble.py), or
# a shared active-high sync preset-to-1 (-> SP). Device-neutral front.py accepts
# these shapes; assemble.py rejects them for parts without the term.
ACCEPTED_DFFS = ("$_DFF_P_", "$_DFF_PP0_", "$_DFF_PP1_", "$_SDFF_PP1_")
# Also passed through: an active-low async reset or set, which assemble.py maps to
# the AR term's complement, and a falling-edge clock, which no GAL register has;
# assemble.py refuses that by name, so the error names the register.
ACCEPTED_DFFS += ("$_DFF_N_",) + tuple(f"$_DFF_{e}{r}{v}_" for e in "PN" for r in "PN"
                                       for v in "01" if (e, r) != ("P", "P"))


def check_sequential(mod, top):
    """Allow the rising-edge D-flip-flops in ACCEPTED_DFFS (one global clock);
    reject every other sequential shape. dfflegalize has already folded
    clock-enable and synchronous reset into the D cone, so anything else left
    here (latch, SR, memory) genuinely can't map to a GAL register."""
    bad = {}
    clocks = set()
    for c in mod.get("cells", {}).values():
        t = c["type"]
        if t in ACCEPTED_DFFS:
            clocks.add(tuple(c["connections"]["C"]))
            continue
        if any(t.startswith(p) for p in SEQ_PREFIXES):
            bad[t] = bad.get(t, 0) + 1
    if bad:
        kinds = ", ".join(f"{t}×{n}" for t, n in sorted(bad.items()))
        sys.exit(
            f"front.py: {top!r} uses unsupported sequential logic ({kinds}).\n"
            "The GAL register is a rising-edge D-flip-flop with ONE global clock;\n"
            "it has no SR/transparent latch and no memory. Use a synchronous reset\n"
            "(it folds into product terms); an async reset-to-0 or set-to-1 maps\n"
            "only on a part with a global AR term (the GAL22V10).")
    # More than one clock is the device's call: a GAL has one, and assemble.py
    # says so per output.


# ---- per-output SOP report --------------------------------------------------

def net_names(mod):
    name = {}
    for pn, p in mod["ports"].items():
        for i, b in enumerate(p["bits"]):
            name[b] = f"{pn}[{i}]" if len(p["bits"]) > 1 else pn
    for nn, net in mod["netnames"].items():
        if nn.startswith("$"):
            continue
        for i, b in enumerate(net["bits"]):
            name.setdefault(b, f"{nn}[{i}]" if len(net["bits"]) > 1 else nn)
    return name


def output_drivers(mod):
    """net id -> (cell_type, cell) for every cell output bit."""
    drv = {}
    for c in mod["cells"].values():
        for port, d in c.get("port_directions", {}).items():
            if d == "output":
                for b in c["connections"][port]:
                    drv[b] = c
    return drv


def decode_sop(cell, nm):
    """$sop cell -> readable sum-of-products string + product-term count.
    Yosys packs each input as a (complement, true) bit pair."""
    A = cell["connections"]["A"]
    W = int(cell["parameters"]["WIDTH"], 2)
    D = int(cell["parameters"]["DEPTH"], 2)
    T = cell["parameters"]["TABLE"][::-1]      # LSB-first
    terms = []
    for d in range(D):
        row = T[d * 2 * W:(d + 1) * 2 * W]
        lits = []
        for i in range(W):
            neg, pos = row[2 * i], row[2 * i + 1]
            if pos == "1":
                lits.append(nm.get(A[i], f"n{A[i]}"))
            elif neg == "1":
                lits.append("!" + nm.get(A[i], f"n{A[i]}"))
        terms.append("(" + " & ".join(lits) + ")" if lits else "1")
    return " | ".join(terms) if terms else "0", D


def report(mod, top):
    nm = net_names(mod)
    drv = output_drivers(mod)
    print(f"\nSOP front end: {top}")
    outs = [(pn, p) for pn, p in mod["ports"].items() if p["direction"] == "output"]
    width = max((len(f"{pn}[{i}]") for pn, p in outs
                 for i in range(len(p["bits"]))), default=8)
    total_pt = 0
    for pn, p in outs:
        for i, b in enumerate(p["bits"]):
            label = f"{pn}[{i}]" if len(p["bits"]) > 1 else pn
            cell = drv.get(b)
            oe = reg = ""
            src_net = b
            # tri-state output (outermost): unwrap the $_TBUF_, note the OE.
            if cell and cell["type"] in ("$_TBUF_", "$tribuf"):
                conns = cell["connections"]
                j = conns["Y"].index(b)
                en = conns["E"][0]
                oe = "  OE=" + (nm.get(en, f"n{en}") if not isinstance(en, str)
                                else f"const{en}")
                src_net = conns["A"][j]
                cell = drv.get(src_net)
            # registered output (may sit behind the buffer): unwrap the D-FF to its
            # D net; note the global AR (async $_DFF_PP0_) or SP (sync $_SDFF_PP1_).
            if cell and cell["type"] in ACCEPTED_DFFS:
                reg = {"$_DFF_PP0_": "  [reg+AR]",
                       "$_DFF_PN0_": "  [reg+AR, active-low]",
                       "$_DFF_PP1_": "  [reg+AS]",
                       "$_DFF_PN1_": "  [reg+AS, active-low]",
                       "$_SDFF_PP1_": "  [reg+SP]"}.get(cell["type"], "  [reg]")
                src_net = cell["connections"]["D"][0]
                cell = drv.get(src_net)
            inv = False
            # follow a single inverter to the SOP behind it
            if cell and cell["type"] in ("$_NOT_", "$not"):
                inv = True
                src_net = cell["connections"]["A"][0]
                cell = drv.get(src_net)
            if cell and cell["type"] == "$sop":
                expr, pts = decode_sop(cell, nm)
                total_pt += pts
                shown = f"!({expr})" if inv else expr
                print(f"  {label:<{width}} : {pts:>2} PT   = {shown}{reg}{oe}")
            elif isinstance(src_net, str):           # tied to a constant ('0'/'1')
                print(f"  {label:<{width}} :  - const {src_net}{reg}{oe}")
            else:                                    # direct wire / buffer
                lit = ("!" if inv else "") + nm.get(src_net, f"n{src_net}")
                print(f"  {label:<{width}} :  - direct = {lit}{reg}{oe}")
    print(f"  {'':<{width}}   {total_pt:>2} PT total\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="+", help="Verilog source file(s)")
    ap.add_argument("--top", required=True, help="top module name")
    ap.add_argument("-o", "--outdir", default="build", help="output dir (default: build)")
    a = ap.parse_args()

    json_path = synth(a.top, a.sources, a.outdir)
    mod = load_module(json_path, a.top)
    check_sequential(mod, a.top)
    report(mod, a.top)
    print(f"front.py: wrote {json_path}")


if __name__ == "__main__":
    main()
