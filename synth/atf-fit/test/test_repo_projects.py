#!/usr/bin/env python3
"""Gate: ``repo_projects`` -- how the whole-repo gates find the designs they check.

``test_words``, ``test_words_equiv`` and ``test_pack_equiv`` check every project
the repo builds. A glob like ``*/build/*.json`` would look one folder deep, and
only at what a build had left: a project one folder deeper would drop out of all
three while they went on passing.

On a made-up tree in a temporary folder:

  A. a project is found at ANY depth, by its Makefile; a Makefile that does not
     include synth/project.mk, a GAL project, and anything under archive/ or the
     tool's synth/ are not ATF15xx projects;
  B. ``outputs`` returns each project's ``build/<top><suffix>``;
  C. a project missing that output is an ERROR naming it, not a smaller list;
  D. no project at all is an error;
  E. a build output no project claims is an error naming it;
  F. no fixture is an error;
  G. a Makefile that includes project.mk but sets no TOP is an error;
  H. each of the three gates takes its designs from ``repo_projects.outputs``
     and globs nothing under the repo itself.

And on this repo: every project's outputs exist, and the two in ``examples/``
are among them.

Host or container, stdlib only:   python3 test/test_repo_projects.py
"""
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import repo_projects as rp                                # noqa: E402

ok = True
GATES = ("test_words.py", "test_words_equiv.py", "test_pack_equiv.py")
INCLUDE = "include $(PLD_TOOL)/synth/project.mk\n"


def check(cond, msg, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'OK' if cond else 'XX'}] {msg}{('  — ' + detail) if detail else ''}")


def error_of(fn, *args):
    """The message `fn` stops with, or None if it returns."""
    try:
        fn(*args)
    except SystemExit as e:
        return str(e)
    return None


def project(root, rel, top, device=None, built=(".words.json", ".word.json")):
    d = root / rel
    d.mkdir(parents=True)
    (d / "Makefile").write_text(f"TOP := {top}\n"
                                + (f"DEVICE := {device}\n" if device else "")
                                + "PLD_TOOL ?= ..\n" + INCLUDE)
    (d / "build").mkdir()
    for s in built:
        (d / "build" / f"{top}{s}").write_text("{}")
    return d


def tree(root):
    """Two ATF15xx projects at depths 1 and 3, plus everything that must not
    count as one."""
    project(root, "alpha", "alpha")
    project(root, "tests/sub/deep", "deep", device="ATF1502AS")
    project(root, "gal", "dec", device="ATF22V10C", built=())
    (root / "notproj").mkdir()
    (root / "notproj" / "Makefile").write_text("all:\n\techo not a project\n")
    project(root, "archive/old", "old")
    project(root, "synth/atf-fit/designs/fixture", "fixture")
    (root / "synth" / "atf-fit" / "build").mkdir(parents=True)
    (root / "synth" / "atf-fit" / "build" / "scratch.words.json").write_text("{}")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        tree(root)

        # A
        found = {str(p.folder.relative_to(root)): p.device for p in rp.projects(root)}
        check(found == {"alpha": "ATF1504AS", "tests/sub/deep": "ATF1502AS"},
              "projects at depth 1 and 3 found; GAL, non-project, archive/, synth/ not",
              str(found))

        # B
        outs = [str(p.relative_to(root)) for p in rp.outputs(".words.json", root)]
        check(outs == ["alpha/build/alpha.words.json",
                       "tests/sub/deep/build/deep.words.json"],
              "outputs: build/<top>.words.json of each", str(outs))

        # C
        (root / "tests/sub/deep/build/deep.word.json").unlink()
        err = error_of(rp.outputs, ".word.json", root)
        check(err is not None and "tests/sub/deep" in err,
              "a project missing its output stops the gate, naming it", repr(err))

        # E
        (root / "orphan" / "build").mkdir(parents=True)
        (root / "orphan" / "build" / "lost.words.json").write_text("{}")
        err = error_of(rp.outputs, ".words.json", root)
        check(err is not None and "orphan/build/lost.words.json" in err,
              "a build output no project claims stops the gate, naming it",
              repr(err))

        # G
        (root / "notop").mkdir()
        (root / "notop" / "Makefile").write_text(INCLUDE)
        err = error_of(rp.projects, root)
        check(err is not None and "notop" in err and "TOP" in err,
              "project.mk included with no TOP stops the gate", repr(err))

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        # D
        err = error_of(rp.outputs, ".words.json", root)
        check(err is not None and "no ATF1502AS/ATF1504AS project" in err,
              "no project at all stops the gate", repr(err))
        # F
        err = error_of(rp.fixtures, ".words.json", root)
        check(err is not None and "no fixture" in err,
              "no fixture stops the gate", repr(err))

    # H
    for gate in GATES:
        src = (HERE / gate).read_text()
        check("repo_projects.outputs(" in src and "REPO.glob(" not in src
              and "REPO.rglob(" not in src,
              f"{gate} finds designs through repo_projects only")

    # This repo.
    words = rp.outputs(".words.json")
    word = rp.outputs(".word.json")
    rel = sorted(str(p.parent.parent.relative_to(rp.REPO)) for p in words)
    check(len(words) == len(word) == len(rp.projects()),
          f"this repo: every project has both outputs ({len(words)} projects)")
    check({"examples/alu", "examples/counter"} <= set(rel),
          "this repo: examples/alu and examples/counter are covered")
    check(len(rp.fixtures(".words.json")) > 0 and len(rp.fixtures(".word.json")) > 0,
          f"this repo: {len(rp.fixtures('.words.json'))} fixtures")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
