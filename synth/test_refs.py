#!/usr/bin/env python3
"""Gate: references to projects point at things that exist, and nothing cites history.

Moving a folder breaks every reference to it, and nothing else notices: a doc
names a path that is gone, a Makefile's `PLD_TOOL ?= ..` no longer reaches the
tool. This gate checks every text file git tracks or would add:

  A. every path naming a PROJECT folder (any folder whose Makefile includes
     synth/project.mk) or a group folder (examples/, tests/) resolves -- from the
     referencing file's folder or one of its parents up to the repo root.
     Counted as a path: it ends in `/`, its last part has an extension, or its
     second part exists inside a folder of that name. So `tests/fbrep/` is
     checked and the prose `counter/toggle` is not;
  B. every `../` path resolves the same way, from the file's folder or a parent;
  C. every project Makefile's `PLD_TOOL ?= <dir>` reaches <dir>/synth/project.mk;
  E. no file cites a git object (`<commit>:<path>`) or the vendor fitter's
     archive: history belongs in git, not in the files.

Not checked: paths through a `build/` folder (generated), wildcards and
placeholders (`*`, `<top>`, `$(...)`), absolute and home paths, and shorthand
for paths outside projects (`designs/pt3` for synth/atf-fit/designs/pt3).

A self-test on a made-up tree shows each check failing first.

On the host (no container):   python3 synth/test_refs.py
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE / "atf-fit" / "test"))
import repo_projects                                      # noqa: E402

GROUPS = ("examples", "tests")
TEXT = (".md", ".py", ".sh", ".mk", ".txt", ".v", ".pins", ".ys", ".cfg")
UNTRACKED = {".git", "build", "venv", "__pycache__"}       # outside git, never checked
TOKEN = re.compile(r"(?<![\w./~$<{*@-])((?:\.\./)*[A-Za-z_][\w.-]*(?:/[\w.-]+)*/?)")
CITE = re.compile(r"(vendor-archive:)?(archive/vendor-fitter/[\w./<>*-]*)")
GITREF = re.compile(r"(?<![\w/-])(vendor-archive|[0-9a-f]{7,40}):([A-Za-z_][\w./<>*-]*)")
GITREF_BEFORE = re.compile(r"(?:vendor-archive|[0-9a-f]{7,40}):$")


def tracked(repo):
    """Text files git knows or would add (not ignored) that exist on disk, so
    moved files count before the move is committed. Without git, every file
    outside the folders git would ignore."""
    if (Path(repo) / ".git").exists():
        names = subprocess.run(["git", "ls-files", "--cached", "--others",
                                "--exclude-standard"], cwd=repo, capture_output=True,
                               text=True, check=True).stdout.split()
        names = [n for n in names if (Path(repo) / n).is_file()]
    else:
        names = [str(p.relative_to(repo)) for p in Path(repo).rglob("*")
                 if p.is_file() and not UNTRACKED & set(p.relative_to(repo).parts)]
    return sorted(n for n in names
                  if (Path(repo) / n).resolve() != Path(__file__).resolve()
                  and (Path(n).suffix in TEXT or Path(n).name == "Makefile"))


def resolves(repo, f, ref):
    """From the referencing file's folder, or a parent of it up to the repo."""
    here = (repo / f).parent
    bases = [here] + [a for a in here.parents if a == repo or repo in a.parents]
    return any((b / ref).exists() for b in bases)


def scope(repo):
    projects = {p.folder.name for p in repo_projects._walk(repo)[0]}
    return projects | set(GROUPS)


def children(repo):
    """{folder name: names inside every folder of that name} -- for is_path."""
    index = {}
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = [d for d in dirnames if d not in UNTRACKED]
        index.setdefault(Path(dirpath).name, set()).update(dirnames + filenames)
    return index


def is_path(index, parts, ref):
    if ref.endswith("/") or "." in parts[-1]:
        return True
    return len(parts) > 1 and parts[1] in index.get(parts[0], ())


def check_refs(repo):
    """A/B -> (references checked, [(file, line, ref, why)] that do not resolve)."""
    repo = Path(repo).resolve()
    names, index, bad, n = scope(repo), children(repo), [], 0
    for f in tracked(repo):
        for lineno, line in enumerate((repo / f).read_text(errors="replace").splitlines(), 1):
            for m in TOKEN.finditer(line):
                ref = m.group(1).rstrip(".,;:)")
                parts = [p for p in ref.split("/") if p and p != ".."]
                if GITREF_BEFORE.search(line[:m.start()]):
                    continue                    # <commit>:<path> -- check E's
                if (not parts or "build" in parts or "://" in line[max(0, m.start() - 3):m.end() + 3]):
                    continue
                if ref.startswith("../"):                                   # B
                    n += 1
                    if not resolves(repo, f, ref):
                        bad.append((f, lineno, ref, "../ path"))
                    continue
                if not ("/" in ref and parts[0] in names and is_path(index, parts, ref)):
                    continue
                n += 1                                                      # A
                if not resolves(repo, f, ref):
                    bad.append((f, lineno, ref, "project path"))
    return n, bad


def check_citations(repo):
    """E -> [(file, line, citation)]: every one is a failure."""
    repo = Path(repo).resolve()
    bad = []
    for f in tracked(repo):
        for lineno, line in enumerate((repo / f).read_text(errors="replace").splitlines(), 1):
            for m in GITREF.finditer(line):
                bad.append((f, lineno, f"{m.group(1)}:{m.group(2).rstrip('.,;:)')}"))
            for m in CITE.finditer(line):
                if not m.group(1):              # a prefixed one is a GITREF already
                    bad.append((f, lineno, m.group(2).rstrip(".,;:)")))
    return bad


def check_makefiles(repo):
    """C -> (Makefiles checked, [(Makefile, value)] whose PLD_TOOL misses)."""
    repo = Path(repo).resolve()
    bad, n = [], 0
    for p in repo_projects._walk(repo)[0]:
        m = re.search(r"^\s*PLD_TOOL\s*\?=\s*(\S+)", (p.folder / "Makefile").read_text(), re.M)
        if m:
            n += 1
            if not (p.folder / m.group(1) / "synth" / "project.mk").exists():
                bad.append((str((p.folder / "Makefile").relative_to(repo)), m.group(1)))
    return n, bad


ok = True


def check(cond, msg, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'OK' if cond else 'XX'}] {msg}{('  — ' + detail) if detail else ''}")


def made_up(root):
    """A small repo: two projects, references good and bad, and citations."""
    (root / "synth").mkdir()
    (root / "synth" / "project.mk").write_text("")
    for name, tool in (("alpha", ".."), ("gamma", "..")):     # gamma's is one level short
        d = root / "tests" / name if name == "gamma" else root / name
        d.mkdir(parents=True)
        (d / "Makefile").write_text(f"TOP := {name}\nPLD_TOOL ?= {tool}\n"
                                    "include $(PLD_TOOL)/synth/project.mk\n")
        (d / f"{name}.v").write_text("")
    (root / "notes.md").write_text(
        "fine: alpha/alpha.v tests/gamma/\n"
        "prose: alpha/toggle and gamma/IO\n"
        "dangling: alpha/missing.v and tests/gone/\n")
    (root / "history.md").write_text(
        "a commit: abc1234:alpha/old.v\n"
        "the archive: vendor-archive:archive/vendor-fitter/x/build/x.fit\n"
        "unprefixed: archive/vendor-fitter/y/build/y.fit\n")
    (root / "alpha" / "README.md").write_text(
        "up: ../tests/gamma/gamma.v  gone: ../nowhere/x.md\n")


def self_test():
    print("self-test, on a made-up tree:")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        made_up(root)
        n, bad = check_refs(root)
        refs = {r for _f, _l, r, _w in bad}
        check(refs == {"alpha/missing.v", "tests/gone/", "../nowhere/x.md"},
              "A/B: dangling project and ../ paths flagged; good ones and prose not",
              str(sorted(refs)))
        got = sorted(r for _f, _l, r in check_citations(root))
        check(got == sorted(["abc1234:alpha/old.v",
                             "vendor-archive:archive/vendor-fitter/x/build/x.fit",
                             "archive/vendor-fitter/y/build/y.fit"]),
              "E: a commit citation, an archive citation and a bare archive path "
              "are all flagged", str(got))
        n, bad = check_makefiles(root)
        check(n == 2 and [m for m, _v in bad] == ["tests/gamma/Makefile"],
              "C: a PLD_TOOL that misses the tool is flagged", str(bad))


def main():
    self_test()
    print("this repo:")
    n, bad = check_refs(REPO)
    check(n > 0 and not bad, f"A/B: {n} references to projects and ../ paths resolve",
          "; ".join(f"{f}:{l} {r}" for f, l, r, _w in bad[:25]))
    bad = check_citations(REPO)
    check(not bad, "E: no file cites a commit or the vendor archive",
          "; ".join(f"{f}:{l} {r}" for f, l, r in bad[:15]))
    n, bad = check_makefiles(REPO)
    check(n > 0 and not bad, f"C: {n} project Makefiles reach the tool with PLD_TOOL ?=",
          "; ".join(f"{m} ({v})" for m, v in bad))
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
