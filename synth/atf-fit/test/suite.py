#!/usr/bin/env python3
"""Run every fitter gate -- ``test/test_*.py`` -- and give one verdict.

    python3 synth/atf-fit/test/suite.py              # every gate
    python3 synth/atf-fit/test/suite.py pack words   # gates whose name contains one

Run it ON THE HOST, with the ``yosys-dev`` container running
(``./docker/yosys.sh start``). Each gate runs where its tools are:

* a gate with a line ``# suite: host`` runs on the host -- it drives the container
  itself with ``docker exec`` (``test_pack_equiv``, ``test_words_equiv``);
* every other gate runs inside the container, where z3, yosys and prjbureau are.

``test_pack_equiv`` gets ``ATF_FIT_EQUIV_JOBS=0``: one design per core.

A gate passes only by exiting 0. Anything else -- a failure, a crash, a gate that
cannot start -- fails the suite, and that gate's failure lines (`XX`, `FAIL`,
`ERR`, `Traceback`) are shown wherever they are, then its last lines, so a
per-design failure line is not lost above the tail. Nothing is skipped: a stopped container, no gate found, or a name matching no gate is a
FAIL. Exit status 0 only if every gate passed.

``test_suite.py`` is the gate for this script.
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent          # synth/atf-fit/test
ROOT = HERE.parent                              # synth/atf-fit: gates run from here
REPO = ROOT.parent.parent
CONTAINER = "yosys-dev"
SHARE = "/share"                                # docker/yosys.sh: repo root -> /share
HOST_MARK = "# suite: host"
TAIL = 25
FAILURE = re.compile(r"\b(XX|FAIL|ERR|Traceback)\b")


def gates(folder=HERE, only=()):
    found = sorted(Path(folder).glob("test_*.py"))
    return [g for g in found if not only or any(o in g.name for o in only)]


def runs_on_host(gate):
    return any(l.strip() == HOST_MARK for l in Path(gate).read_text().splitlines())


def host_cmd(gate):
    return [sys.executable, f"test/{gate.name}"]


def container_cmd(gate):
    return ["docker", "exec", CONTAINER, "bash", "-lc",
            f"cd {SHARE}/{ROOT.relative_to(REPO)} && python3 test/{gate.name}"]


def execute(gate):
    """Run one gate where it belongs -> (exit status, its output)."""
    cmd = host_cmd(gate) if runs_on_host(gate) else container_cmd(gate)
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "ATF_FIT_EQUIV_JOBS": "0"})
    except OSError as e:
        return 127, f"could not start: {e}"
    return r.returncode, r.stdout + r.stderr


def container_up():
    try:
        return subprocess.run(["docker", "exec", CONTAINER, "true"],
                              capture_output=True).returncode == 0
    except OSError:
        return False


def inside_container():
    return os.path.exists("/.dockerenv")


def run(found, execute=execute):
    """Run each gate; print one line per gate. -> the names that failed."""
    failed = []
    for g in found:
        start = time.time()
        rc, out = execute(g)
        where = "host" if runs_on_host(g) else "container"
        print(f"{'PASS' if rc == 0 else 'FAIL'}  {g.name:30s} {where:9s} "
              f"{time.time() - start:5.0f}s", flush=True)
        if rc != 0:
            failed.append(g.name)
            every = out.rstrip().splitlines()
            tail = every[-TAIL:]
            marked = [l for l in every[:-TAIL] if FAILURE.search(l)]
            lines = marked + (["        ..."] if marked else []) + tail
            print("        " + "\n        ".join(lines or [f"(exit {rc}, no output)"]),
                  flush=True)
    return failed


def main(argv=None, folder=HERE, execute=execute, container_up=container_up,
         inside_container=inside_container):
    only = list(sys.argv[1:] if argv is None else argv)
    if inside_container():
        print("FAIL: run this on the host, not inside the container -- it runs the "
              "container-side gates itself.")
        return 1
    found = gates(folder, only)
    if not found:
        print(f"FAIL: no gate matches {' '.join(only)}" if only
              else f"FAIL: no test_*.py in {folder}")
        return 1
    if not container_up():
        print(f"FAIL: the {CONTAINER} container is not running, so no gate was "
              f"run.\n      Start it (./docker/yosys.sh start).")
        return 1
    host = sum(runs_on_host(g) for g in found)
    print(f"{len(found)} gate(s): {len(found) - host} in the container, "
          f"{host} on the host")
    start = time.time()
    failed = run(found, execute)
    print(f"\nSUITE: {len(found) - len(failed)} passed, {len(failed)} failed "
          f"({time.time() - start:.0f}s)")
    if failed:
        print("FAILED: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
