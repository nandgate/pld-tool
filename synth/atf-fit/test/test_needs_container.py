#!/usr/bin/env python3
"""Gate: the container-backed gates FAIL when they cannot check -- never skip.

``test_pack_equiv`` and ``test_words_equiv`` run yosys/iverilog in the running
``yosys-dev`` container. A gate that printed SKIP and exited 0 without it would
report green having checked nothing; so would one that counted "no verdict" as
a pass.

  A. container stopped (docker answers, ``docker exec`` fails): both gates exit 1
     and say FAIL;
  B. no docker at all (as inside the container): the same;
  C. a design with no ``.pins``: its verdict is a failure;
  D. a design whose pack has no outputs to compare: its verdict is a failure;
  E. the tally counts any verdict that is not a pass -- ``None`` included -- as a
     failure.

Needs no container; runs anywhere.   python3 test/test_needs_container.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

GATES = ("test_pack_equiv.py", "test_words_equiv.py")
ok = True


def check(cond, msg, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'OK' if cond else 'XX'}] {msg}{('  — ' + detail) if detail else ''}")


def run_gate(gate, path):
    r = subprocess.run([sys.executable, str(HERE / gate)], capture_output=True,
                       text=True, env={**os.environ, "PATH": path})
    return r.returncode, r.stdout + r.stderr


def refuses(rc, out):
    return rc == 1 and "FAIL" in out and "SKIP" not in out and "PASS" not in out


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        stopped = tmp / "stopped"
        stopped.mkdir()
        fake = stopped / "docker"
        fake.write_text("#!/bin/sh\necho 'Error: No such container: yosys-dev' >&2\nexit 1\n")
        fake.chmod(0o755)
        none = tmp / "nodocker"
        none.mkdir()
        for gate in GATES:
            rc, out = run_gate(gate, str(stopped))          # A
            check(refuses(rc, out), f"{gate}: container stopped -> FAIL, exit 1",
                  f"exit {rc}: {out.strip().splitlines()[0] if out.strip() else ''}")
            rc, out = run_gate(gate, str(none))             # B
            check(refuses(rc, out), f"{gate}: no docker at all -> FAIL, exit 1",
                  f"exit {rc}: {out.strip().splitlines()[-1] if out.strip() else ''}")

        import test_pack_equiv as tpe

        # C
        build = tmp / "nopins" / "build"
        build.mkdir(parents=True)
        (build / "lone.words.json").write_text("{}")
        _, verdict, lines = tpe.check_design(build / "lone.words.json")
        check(verdict is False, "a design with no .pins is a failure, not a skip",
              " ".join(lines).strip())

        # D
        d = tmp / "noout"
        (d / "build").mkdir(parents=True)
        (d / "build" / "mute.words.json").write_text("{}")
        (d / "mute.pins").write_text("a  2  in\n")
        real_pack = tpe.pack
        tpe.pack = lambda wj, pins: {"inputs": {"a": {}}, "outputs": {}, "nodes": {}}
        try:
            _, verdict, lines = tpe.check_design(d / "build" / "mute.words.json")
        finally:
            tpe.pack = real_pack
        check(verdict is False, "a design with no outputs to compare is a failure",
              " ".join(lines).strip())

    # E
    class Found:
        fixtures = staticmethod(lambda suffix: [Path("undecided.words.json")])
        outputs = staticmethod(lambda suffix, repo: [])
    saved = (tpe.have_container, tpe.check_design, tpe.repo_projects, sys.argv)
    tpe.have_container = lambda: True
    tpe.check_design = lambda wj: (wj.name, None, [])
    tpe.repo_projects = Found
    sys.argv = ["test_pack_equiv.py"]
    os.environ.pop("ATF_FIT_EQUIV_JOBS", None)
    try:
        rc = tpe.main()
    finally:
        tpe.have_container, tpe.check_design, tpe.repo_projects, sys.argv = saved
    check(rc == 1, "a design with no verdict fails the run", f"main() -> {rc}")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
