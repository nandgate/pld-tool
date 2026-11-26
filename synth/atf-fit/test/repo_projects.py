"""The repo's projects and their build outputs, for the gates that check every
design the repo builds: ``test_words``, ``test_words_equiv``, ``test_pack_equiv``.

A project is found by what DEFINES it -- a ``Makefile`` that includes
``synth/project.mk`` -- at ANY depth.

Every way the list can come up short is an ERROR, never a smaller pass:

* no project found at all;
* a project without the build output a gate reads -- ``make`` it first;
* a build output under a folder no project claims: the discovery itself missed
  something (or a leftover from a renamed ``TOP``: ``make clean`` there);
* no fitter fixture (``synth/atf-fit/designs``) carrying that output.

Not searched: ``.git``, ``archive/``, every ``build/`` (generated) and the tool's
own ``synth/``, whose ``build/`` holds fitter scratch. A project placed inside
``synth/`` would not be found.

The gate for this module is ``test_repo_projects.py``.
"""

import os
import re
from collections import namedtuple
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                      # synth/atf-fit
REPO = ROOT.parent.parent

ATF15XX = ("ATF1502AS", "ATF1504AS")
DEFAULT_DEVICE = "ATF1504AS"            # synth/project.mk: DEVICE ?= ATF1504AS
SKIP = {".git", "archive", "build", "__pycache__"}
TOOL = "synth"

_INCLUDE = re.compile(r"^\s*-?include\s+\S*synth/project\.mk\s*$", re.M)
_TOP = re.compile(r"^\s*TOP\s*[:?]?=\s*(\S+)", re.M)
_DEVICE = re.compile(r"^\s*DEVICE\s*[:?]?=\s*(\S+)", re.M)

Project = namedtuple("Project", "folder top device")


def fail(msg):
    raise SystemExit(f"repo_projects: {msg}")


def _walk(repo):
    """-> (projects, {build folder: [files]}) for every folder under `repo`."""
    repo = Path(repo).resolve()
    projects, builds = [], {}
    for dirpath, dirnames, filenames in os.walk(repo):
        here = Path(dirpath)
        if "build" in dirnames and here != repo / TOOL:
            builds[here / "build"] = sorted(os.listdir(here / "build"))
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP
                             and not (here == repo and d == TOOL))
        if "Makefile" not in filenames:
            continue
        text = (here / "Makefile").read_text(errors="replace")
        if not _INCLUDE.search(text):
            continue                    # not a project (minipro's own, say)
        top = _TOP.search(text)
        if not top:
            fail(f"{here / 'Makefile'} includes synth/project.mk but sets no TOP")
        dev = _DEVICE.search(text)
        projects.append(Project(here, top.group(1),
                                dev.group(1) if dev else DEFAULT_DEVICE))
    return projects, builds


def projects(repo=REPO, family=ATF15XX):
    """Every project of `family` under `repo`, sorted by folder."""
    found = [p for p in _walk(repo)[0] if p.device in family]
    return sorted(found, key=lambda p: str(p.folder))


def outputs(suffix, repo=REPO, family=ATF15XX):
    """``build/<top><suffix>`` of every `family` project under `repo`. Each one
    must exist, and every ``build/*<suffix>`` there must belong to one."""
    found, builds = _walk(repo)
    found = [p for p in found if p.device in family]
    if not found:
        fail(f"no {'/'.join(family)} project under {repo} (looked for Makefiles "
             f"that include synth/project.mk)")
    want = {p.folder / "build" / f"{p.top}{suffix}": p for p in found}
    missing = sorted(str(p.folder) for f, p in want.items() if not f.exists())
    if missing:
        fail(f"{len(missing)} project(s) have no build/<top>{suffix} -- run "
             f"`make` in each:\n  " + "\n  ".join(missing))
    stray = sorted(str(b / n) for b, names in builds.items() for n in names
                   if n.endswith(suffix) and b / n not in want)
    if stray:
        fail(f"build output(s) no project claims -- the discovery missed a "
             f"project, or a leftover from a renamed TOP (`make clean` there):"
             f"\n  " + "\n  ".join(stray))
    return sorted(want)


def fixtures(suffix, root=ROOT):
    """The fitter's own fixtures, ``synth/atf-fit/designs/*/*<suffix>``."""
    found = sorted(Path(root).glob(f"designs/*/*{suffix}"))
    if not found:
        fail(f"no fixture {Path(root) / 'designs'}/*/*{suffix}")
    return found
