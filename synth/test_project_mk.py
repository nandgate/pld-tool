#!/usr/bin/env python3
"""Gate for synth/project.mk: a project builds the same wherever it lives.

Runs on the HOST, the way a user builds: plain `make`, typed in a project
folder OUTSIDE this repo whose Makefile names no path (`include
$(PLD_TOOL)/synth/project.mk`). The build passes itself to a fresh yosys-dev
container that sees only the project and the tool (synth/container-make.sh), so
this needs Docker and the image, but not a running container.

For one ATF15xx design and one GAL design it copies the project's own files to a
temporary folder, runs `make` there, and requires:

  A. the programming files are BYTE-IDENTICAL to the same design built in the repo
     (the ATF .jed and .svf; the GAL .jed and test vectors);
  B. changing DEVICE in the project's Makefile changes the output -- else a settings
     edit is silently ignored and A could be comparing two stale files;
  C. an unsupported DEVICE is refused by name, before anything runs;
  D. a goal meant for the programmer, typed in the container, is refused;
  E. `make -B` typed on the host rebuilds in the container;
  F. a GAL `TEST_ARGS := --sequential` project takes its vectors from the trace
     its testbench writes (byte-identical to logicic.py --trace run directly),
     and a testbench edit rebuilds them;
  G. `make test` for an ATF1502AS (the DK3 board, which has no socket test) is
     refused by name before anything runs.

Mutations, each caught:
  * drop $(SETTINGS) from the three GAL rules        -> B fails
  * pass the GAL assembler a fixed --device          -> B fails
  * point the ATF flow at another package            -> the counter build fails
  * stop container-make.sh passing make's flags on   -> E fails
(Dropping $(SETTINGS) from the GAL .jed rule ALONE is not a defect and is not
caught: the .jed still rebuilds through $(SOP_JSON), which depends on it.)
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ENV = dict(os.environ, PLD_TOOL=str(REPO))
fails = 0


def check(ok, what):
    global fails
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}")
    fails += not ok
    return ok


def make(cwd, *args):
    return subprocess.run(["make", *args], cwd=cwd, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, env=ENV)


def in_image(mounts, *cmd):
    """Run a command in a fresh yosys-dev container, the tool read-only at /tool."""
    vols = ["-v", f"{REPO}:/tool:ro"]
    for host, inside in mounts:
        vols += ["-v", f"{host}:{inside}"]
    return subprocess.run(["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
                           *vols, "yosys-dev", *cmd], capture_output=True, text=True)


def project(root, name, files, settings):
    d = root / name
    d.mkdir()
    for f in files:
        shutil.copy(f, d / f.name)
    (d / "Makefile").write_text("".join(f"{s}\n" for s in settings)
                                + "include $(PLD_TOOL)/synth/project.mk\n")
    return d


def same(a, b):
    return a.exists() and b.exists() and a.read_bytes() == b.read_bytes()


def show(r):
    print(r.stdout[-800:], r.stderr[-800:])


def run(root):
    # --- ATF15xx: examples/counter, built in the repo and outside it ----------
    src = REPO / "examples" / "counter"
    r = make(src, "atf-fit")
    if not check(r.returncode == 0, "counter builds in the repo"):
        return show(r)
    d = project(root, "counter",
                [src / "counter.v", src / "counter_tb.v", src / "counter.pins"],
                ["TOP := counter"])
    r = make(d)
    if not check(r.returncode == 0, "counter builds outside the repo with plain `make`"):
        return show(r)
    for f in ("counter.atf-fit.jed", "counter.atf-fit.svf"):
        check(same(src / "build" / f, d / "build" / f), f"A  {f} byte-identical")
    check((d / "build" / "counter.vcd").exists(), "   `make` also ran the testbench")

    # E: make -B on the host must rebuild in the container. FUTURE-date the .jed:
    # then only -B can make the container rewrite it (backdating it would make
    # it out of date, and it would be rebuilt with or without -B).
    jed = d / "build" / "counter.atf-fit.jed"
    future = jed.stat().st_mtime + 10**7
    os.utime(jed, (future, future))
    r = make(d, "-B", "atf-fit")
    check(r.returncode == 0 and jed.stat().st_mtime < future,
          "E  `make -B` on the host rebuilds in the container")

    # --- GAL: a registered 22V10 design with test vectors --------------------
    ref = root / "cntr-ref"
    ref.mkdir()
    r = in_image([(ref, "/ref")], "bash", "-c",
                 "cd /tool/synth/gal && "
                 "python3 front.py --top cntr test/cntr.v -o /ref >/dev/null && "
                 "python3 assemble.py /ref/cntr.json test/cntr.pins --top cntr "
                 "--device ATF22V10C -o /ref/cntr.jed >/dev/null && "
                 "python3 logicic.py /ref/cntr.json test/cntr.pins --top cntr "
                 "--device ATF22V10C --clock-walk 18 -o /ref/cntr.logicic.xml >/dev/null")
    if not check(r.returncode == 0, "cntr builds with the GAL scripts directly"):
        return show(r)
    gal = REPO / "synth" / "gal"
    d = project(root, "cntr", [gal / "test" / "cntr.v", gal / "test" / "cntr.pins"],
                ["TOP := cntr", "DEVICE := ATF22V10C", "TEST_ARGS := --clock-walk 18"])
    r = make(d)
    if not check(r.returncode == 0, "cntr builds outside the repo with plain `make`"):
        return show(r)
    for f in ("cntr.jed", "cntr.logicic.xml"):
        check(same(ref / f, d / "build" / f), f"A  {f} byte-identical")

    # B: a settings edit must rebuild. Another name for the same fuse map changes
    # only the JED note, which is enough to see whether it was rebuilt.
    mk = d / "Makefile"
    mk.write_text(mk.read_text().replace("ATF22V10C", "GAL22V10D"))
    r = make(d)
    check(r.returncode == 0 and not same(ref / "cntr.jed", d / "build" / "cntr.jed"),
          "B  changing DEVICE in the Makefile rebuilds the .jed")

    # C: an unsupported part is refused by name.
    mk.write_text(mk.read_text().replace("GAL22V10D", "ATF1508AS"))
    r = make(d)
    check(r.returncode != 0 and "ATF1508AS" in r.stderr and "not a part" in r.stderr,
          "C  DEVICE := ATF1508AS is refused by name")

    # D: `make program` inside the container is refused, not attempted.
    r = in_image([(src, "/project")], "make", "-C", "/project", "PLD_TOOL=/tool", "program")
    check(r.returncode != 0 and "runs on the host" in r.stderr,
          "D  `make program` in the container is refused")

    # G: an ATF1502AS project has no socket test; it must say so, not crash.
    dk3 = REPO / "examples" / "dk3gate"
    d = project(root, "dk3gate", [dk3 / "dk3gate.v", dk3 / "dk3gate_tb.v", dk3 / "dk3gate.pins"],
                ["TOP := dk3gate", "DEVICE := ATF1502AS"])
    r = make(d, "test")
    check(r.returncode != 0 and "DK3" in r.stderr and not (d / "build").exists(),
          "G  `make test` on an ATF1502AS is refused by name, nothing built")

    # --- GAL: the vectors are the testbench's trace --------------------------
    gtest = gal / "test"
    ref = root / "cntrtrace-ref"
    ref.mkdir()
    r = in_image([(ref, "/ref")], "bash", "-c",
                 "cd /ref && iverilog -g2012 -o tb.vvp /tool/synth/gal/test/cntr.v "
                 "/tool/synth/gal/test/cntr_tb.v && vvp -n tb.vvp >/dev/null && "
                 "cd /tool/synth/gal && "
                 "python3 front.py --top cntr test/cntr.v -o /ref >/dev/null && "
                 "python3 logicic.py /ref/cntr.json test/cntr.pins --top cntr "
                 "--device GAL22V10 --trace /ref/cntr.truth --repeat 2 "
                 "-o /ref/cntr.logicic.xml >/dev/null")
    if not check(r.returncode == 0, "cntr's trace builds with the GAL scripts directly"):
        return show(r)
    d = project(root, "cntrtrace", [gtest / "cntr.v", gtest / "cntr_tb.v", gtest / "cntr.pins"],
                ["TOP := cntr", "DEVICE := GAL22V10", "TEST_ARGS := --sequential --repeat 2"])
    r = make(d)
    if not check(r.returncode == 0, "cntr builds outside the repo with --sequential"):
        return show(r)
    xml = d / "build" / "cntr.logicic.xml"
    check(same(ref / "cntr.logicic.xml", xml), "F  cntr.logicic.xml byte-identical")
    tb = d / "cntr_tb.v"
    tb.write_text(tb.read_text().replace("localparam STEPS = 18;", "localparam STEPS = 19;"))
    r = make(d)
    check(r.returncode == 0 and xml.exists() and not same(ref / "cntr.logicic.xml", xml),
          "F  a testbench edit rebuilds the vectors")


def main():
    if Path("/.dockerenv").exists():
        sys.exit("test_project_mk: run this on the host, not in the container")
    root = Path(tempfile.mkdtemp(prefix="project-mk-test-"))
    try:
        run(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print("\nall checks pass" if not fails else f"\n{fails} check(s) FAILED")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
