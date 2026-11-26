"""Expectations from the RTL, for the fitter's own gates.

The expected values come from the design's own Verilog, run in iverilog over every input row, and the fuses are
walked against them by `jedwalk.walk`, which shares nothing with `pack.py`.

    from rtl_oracle import walk_design
    bad, rows = walk_design(dev, fuses, ROOT / "designs" / "gate2")

Combinational designs only, as in `jedwalk`: `in` and `out` rows, where an `out`
may be tri-stated and its `z` rows are checked as hi-Z. A design with state is
proven on the part, not here.

What this does NOT prove: the walker decodes fuses through the same device
database the assembler writes them with, so a database error that both share
passes here. The programmed part is what catches that.
"""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atf15xx"))

from jedwalk import walk, macrocell_of_pin                 # noqa: E402
from logicic import parse_pins                              # noqa: E402

# Every input combination is enumerated, so the table is 2**n rows.
MAX_INPUTS = 20


def rtl_truth(vfile, top, ins, outs, drop_x=False):
    """Run `vfile`'s module `top` over every combination of `ins` and return
    ``[(in_bits, out_bits)]`` as strings, the first input as the leftmost bit.

    An output the RTL leaves at `x` raises: that row has no expectation, and a
    gate must not quietly compare against one. `drop_x=True` drops those rows
    instead, for a pad the design releases (an `inout` read back while nothing
    drives it); the caller must check how many rows are left."""
    if len(ins) > MAX_INPUTS:
        raise ValueError(f"{top}: {len(ins)} inputs is more than {MAX_INPUTS}")
    n = len(ins)
    decl = "".join(f"  reg {s};\n" for s in ins) + \
        "".join(f"  wire {s};\n" for s in outs)
    conn = ", ".join(f".{s}({s})" for s in ins + outs)
    assign = "".join(f"      {s} = oracle_i[{n - 1 - k}];\n" for k, s in enumerate(ins))
    fmt = "%b" * n + " " + "%b" * len(outs)
    tb = f"""`timescale 1ns/1ps
module rtl_oracle_tb;
{decl}  integer oracle_n;
  reg [{max(n - 1, 0)}:0] oracle_i;
  oracle_dut dut({conn});
  initial begin
    for (oracle_n = 0; oracle_n < {1 << n}; oracle_n = oracle_n + 1) begin
      oracle_i = oracle_n;
{assign}      #1 $display("{fmt}", {", ".join(ins + outs)});
    end
    $finish;
  end
endmodule
"""
    out = _run(vfile, top, tb)
    rows, dropped = [], 0
    for line in out.splitlines():
        f = line.split()
        if len(f) != 2 or len(f[0]) != n:
            continue
        if "x" in f[1]:
            if drop_x:
                dropped += 1
                continue
            raise ValueError(f"{top}: the RTL leaves an output at x for inputs "
                             f"{f[0]} ({f[1]})")
        rows.append((f[0], f[1]))
    if len(rows) + dropped != 1 << n:
        raise RuntimeError(f"{top}: iverilog printed {len(rows)} rows, "
                           f"expected {1 << n}:\n{out}")
    return rows


def _run(vfile, top, tb):
    """Compile `tb` against a copy of `vfile` and return what it prints."""
    # The top module is renamed in a copy: `tri1` is a design here and also a
    # Verilog net-type keyword, which yosys accepts as a module name and
    # iverilog does not. The name has no bearing on what the module computes.
    src, count = re.subn(rf"\bmodule\s+{re.escape(top)}\b", "module oracle_dut",
                         Path(vfile).read_text())
    if count != 1:
        raise ValueError(f"{vfile}: expected one `module {top}`, found {count}")
    with tempfile.TemporaryDirectory() as td:
        dutf = Path(td) / "dut.v"
        dutf.write_text(src)
        tbf = Path(td) / "tb.v"
        tbf.write_text(tb)
        exe = Path(td) / "tb.vvp"
        r = subprocess.run(["iverilog", "-g2012", "-o", str(exe), str(dutf), str(tbf)],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"{top}: iverilog failed:\n{r.stderr}")
        out = subprocess.run(["vvp", "-n", str(exe)], check=True,
                             capture_output=True, text=True).stdout
    return out


def walk_design(dev, fuses, design_dir, top=None):
    """Walk `fuses` against the RTL of the design in `design_dir`
    (`<top>.v` + `<top>.pins`). Returns ``(disagreements, rows)``; an empty
    first element is a pass."""
    d = Path(design_dir)
    top = top or d.name
    rows = parse_pins(str(d / f"{top}.pins"))
    for sig, pin, role in rows:
        if role not in ("in", "out"):
            raise ValueError(f"{top}: {sig} is `{role}`; only combinational "
                             f"designs (`in`/`out` rows) can be walked")
        if pin is None:
            raise ValueError(f"{top}: {sig} is `auto`; place every signal")
    ins = [(s, p) for s, p, r in rows if r == "in"]
    outs = [(s, p) for s, p, r in rows if r == "out"]
    return walk_rtl(dev, fuses, d / f"{top}.v", top, ins, outs)


def walk_rtl(dev, fuses, vfile, top, ins, outs):
    """Walk `fuses` against module `top` of `vfile`, with the pins given
    directly as ``[(signal, tqfp)]`` -- for a placement that is not a `.pins`
    file. Returns ``(disagreements, rows)``."""
    truth = rtl_truth(vfile, top, [s for s, _ in ins], [s for s, _ in outs])
    bad = walk(dev, fuses, ins, outs, truth)[0]
    return bad, truth


def _pin_rows(design_dir, top):
    rows = parse_pins(str(Path(design_dir) / f"{top}.pins"))
    if any(pin is None for _, pin, _ in rows):
        raise ValueError(f"{top}: an `auto` row has no pin; place every signal")
    return rows


def rtl_clocked(vfile, top, clk, ins, outs, steps, clr=None):
    """Clock module `top` once per step and return the outputs after each edge.

    `steps` is a list of ``{signal: bit}`` over `ins`, applied before the
    rising edge of `clk`. `clr`, when given, is an active-low asynchronous
    clear held released (1) throughout. Returns a list of output strings, the
    first output leftmost; an output left at x raises, as in `rtl_truth`."""
    decl = "".join(f"  reg {s};\n" for s in ins + [clk] + ([clr] if clr else [])) + \
        "".join(f"  wire {s};\n" for s in outs)
    conn = ", ".join(f".{s}({s})" for s in ins + [clk] + ([clr] if clr else []) + outs)
    body = f"    {clk} = 0;\n" + (f"    {clr} = 1;\n" if clr else "")
    for st in steps:
        body += "".join(f"    {s} = 1'b{st[s]};\n" for s in ins)
        body += f"    #1 {clk} = 1;\n"
        body += f"    #1 $display(\"{'%b' * len(outs)}\", {', '.join(outs)});\n"
        body += f"    {clk} = 0;\n"
    tb = f"""`timescale 1ns/1ps
module rtl_oracle_tb;
{decl}  oracle_dut dut({conn});
  initial begin
{body}    $finish;
  end
endmodule
"""
    lines = [ln.strip() for ln in _run(vfile, top, tb).splitlines()]
    got = [ln for ln in lines if ln and len(ln) == len(outs) and set(ln) <= set("01xz")]
    if len(got) != len(steps):
        raise RuntimeError(f"{top}: iverilog printed {len(got)} samples for {len(steps)} steps")
    for k, g in enumerate(got):
        if "x" in g:
            raise ValueError(f"{top}: the RTL leaves an output at x after step {k} ({g})")
    return got


def sim_design(dev, fuses, design_dir, steps, top=None):
    """Step `fuses` with `verify.simulate`, one clock edge per step, and compare
    with the RTL clocked the same way. For a design with one `clk` row, `in`
    rows and `out` rows (a `clr` row is held released). Returns
    ``(disagreements, rtl_samples)`` where a disagreement is
    ``(step, expected, got)``.

    `simulate` is our own model of the fabric -- it clocks every register on
    every step and does not model the global clear -- so this is a regression
    check on the fuses, not proof. Stateful designs are proven on the part."""
    from verify import simulate
    d = Path(design_dir)
    top = top or d.name
    rows = _pin_rows(d, top)
    clks = [s for s, _, r in rows if r == "clk"]
    clrs = [s for s, _, r in rows if r == "clr"]
    if len(clks) != 1 or len(clrs) > 1 or any(r not in ("in", "out", "clk", "clr")
                                             for _, _, r in rows):
        raise ValueError(f"{top}: sim_design takes one clock, at most one clear, "
                         f"and `in`/`out` rows")
    ins = [(s, p) for s, p, r in rows if r == "in"]
    outs = [(s, p) for s, p, r in rows if r == "out"]
    want = rtl_clocked(d / f"{top}.v", top, clks[0], [s for s, _ in ins],
                       [s for s, _ in outs], steps, clrs[0] if clrs else None)
    pad = {int(p): m for m, p in dev.pinmap.items()}
    inputs = {f"{pad[p]}_PAD": [st[s] for st in steps] for s, p in ins}
    # The clear is held released on both sides. `simulate` reads an undriven
    # pad as 0, which for an active-low async set would hold it asserted.
    for s, p, r in rows:
        if r == "clr":
            inputs[f"{pad[p]}_PAD"] = 1
    watch = [macrocell_of_pin(dev, p) for _, p in outs]
    trace = simulate(dev, fuses, inputs, len(steps), watch)
    got = ["".join(str(t[m]) for m in watch) for t in trace]
    bad = [(k, w, g) for k, (w, g) in enumerate(zip(want, got)) if w != g]
    return bad, want


def rtl_sequence(vfile, top, ins, outs, rows):
    """Apply `rows` to module `top` in order -- each an input string over `ins`,
    a clock among them as an ordinary level -- and return the outputs after each
    row as strings. An `x` is returned as `x`; the caller decides what a row
    before any state is defined means, and must refuse one anywhere else."""
    n = len(ins)
    decl = "".join(f"  reg {s};\n" for s in ins) + \
        "".join(f"  wire {s};\n" for s in outs)
    conn = ", ".join(f".{s}({s})" for s in ins + outs)
    body = ""
    for r in rows:
        if len(r) != n or set(r) - set("01"):
            raise ValueError(f"{top}: bad row {r!r} for inputs {ins}")
        body += "".join(f"    {s} = 1'b{b};\n" for s, b in zip(ins, r))
        body += f"    #1 $display(\"{'%b' * len(outs)}\", {', '.join(outs)});\n"
    tb = f"""`timescale 1ns/1ps
module rtl_oracle_tb;
{decl}  oracle_dut dut({conn});
  initial begin
{body}    $finish;
  end
endmodule
"""
    got = [ln.strip() for ln in _run(vfile, top, tb).splitlines()
           if len(ln.strip()) == len(outs) and set(ln.strip()) <= set("01xz")]
    if len(got) != len(rows):
        raise RuntimeError(f"{top}: iverilog printed {len(got)} samples for {len(rows)} rows")
    return got
