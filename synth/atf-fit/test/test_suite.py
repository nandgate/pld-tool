#!/usr/bin/env python3
"""Gate: ``suite.py``, the runner for every fitter gate.

On made-up gates in a temporary folder, with the container replaced by stand-ins:

  A. a gate exiting non-zero fails the suite, and its last lines are shown; a
     suite whose gates all exit 0 passes;
  B. a gate marked ``# suite: host`` runs on the host (this Python), every other
     one through ``docker exec`` into the container;
  C. a stopped container fails the suite before any gate runs;
  D. no gate found, or a name matching no gate, fails the suite;
  E. run inside the container, the suite refuses.

And on the real gates: F. the ones that run ``docker exec`` themselves are
exactly the ones marked host -- a host gate left unmarked would run inside the
container and fail there; a marked container gate would run on the host without
its tools.

Runs anywhere, no container needed:   python3 test/test_suite.py
"""
import contextlib
import io
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import suite                                              # noqa: E402

ok = True
DOCKER_EXEC = re.compile(r'subprocess\.run\(\s*\[\s*"docker",\s*"exec"')


def check(cond, msg, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'OK' if cond else 'XX'}] {msg}{('  — ' + detail) if detail else ''}")


def quiet(fn, *args, **kw):
    """Call fn; -> (result, what it printed)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = fn(*args, **kw)
    return r, buf.getvalue()


def local(gate):
    """Stand-in for suite.execute: run the gate file here, whatever its mark."""
    r = subprocess.run([sys.executable, str(gate)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def up():
    return True


def down():
    return False


def outside():
    return False


def main():
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "test_good.py").write_text("print('fine')\n")
        (d / "test_host.py").write_text("# suite: host\nprint('on the host')\n")
        (d / "test_bad.py").write_text(
            "print('line one')\nprint('THE LAST LINE')\nraise SystemExit(3)\n")
        (d / "test_deep.py").write_text(
            "print('  XX  the design that failed')\n"
            "for i in range(60): print(f'  OK  design {i}')\nraise SystemExit(1)\n")
        kw = dict(folder=d, execute=local, container_up=up, inside_container=outside)

        # A
        rc, out = quiet(suite.main, [], **kw)
        check(rc == 1 and "FAIL  test_bad.py" in out and "THE LAST LINE" in out,
              "a gate exiting 3 fails the suite, its last lines shown", f"exit {rc}")
        check("XX  the design that failed" in out,
              "a failure line far above the tail is still shown")
        rc, out = quiet(suite.main, ["good", "host"], **kw)
        check(rc == 0 and "SUITE: 2 passed, 0 failed" in out,
              "gates that all exit 0 pass the suite", f"exit {rc}")

        # B
        host, cont = d / "test_host.py", d / "test_good.py"
        check(suite.runs_on_host(host) and not suite.runs_on_host(cont),
              "the `# suite: host` line marks a gate as host")
        check(suite.host_cmd(host)[0] == sys.executable
              and suite.container_cmd(cont)[:3] == ["docker", "exec", suite.CONTAINER],
              "host gates run in this Python, the rest through docker exec",
              f"{suite.host_cmd(host)} / {suite.container_cmd(cont)[:3]}")

        # C
        ran = []
        rc, out = quiet(suite.main, [], folder=d, container_up=down,
                        inside_container=outside,
                        execute=lambda g: ran.append(g) or (0, ""))
        check(rc == 1 and not ran and "not running" in out,
              "a stopped container fails the suite and runs no gate", f"exit {rc}")

        # D
        rc, out = quiet(suite.main, ["no_such_gate"], **kw)
        check(rc == 1 and "no gate matches" in out, "a name matching no gate fails",
              f"exit {rc}")
        empty = d / "empty"
        empty.mkdir()
        rc, out = quiet(suite.main, [], **{**kw, "folder": empty})
        check(rc == 1 and "no test_*.py" in out, "no gate found fails", f"exit {rc}")

        # E
        ran = []
        rc, out = quiet(suite.main, [], **{**kw, "inside_container": lambda: True,
                                          "execute": lambda g: ran.append(g) or (0, "")})
        check(rc == 1 and not ran and "not inside the container" in out,
              "inside the container the suite refuses and runs no gate", f"exit {rc}")

    # F
    real = suite.gates()
    marked = {g.name for g in real if suite.runs_on_host(g)}
    execs = {g.name for g in real if DOCKER_EXEC.search(g.read_text())}
    check(marked == execs and marked,
          "the gates that docker exec are exactly the ones marked host",
          f"marked {sorted(marked)}, docker exec {sorted(execs)}")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
