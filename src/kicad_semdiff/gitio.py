"""Pull the KiCad files of a project out of two git revisions."""

from __future__ import annotations

import os
import posixpath
import subprocess
from dataclasses import dataclass

KICAD_EXT = (".kicad_sch", ".kicad_pcb", ".kicad_pro")


def _git(repo: str, *args: str, binary: bool = False):
    res = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if res.returncode != 0:
        msg = res.stderr.decode("utf-8", "replace").strip()[:300]
        raise RuntimeError(f"git {args[0]} failed: {msg}")
    return res.stdout if binary else res.stdout.decode("utf-8")


def _safe_parts(path: str) -> list[str] | None:
    parts = path.split("/")
    if not path or path.startswith("/") or any(p in ("", ".", "..") for p in parts):
        return None
    return parts


def changed_files(repo: str, base: str, head: str) -> list[str]:
    args = ["diff", "--name-only", "-z", base] + ([] if head == "WORKTREE" else [head]) + ["--"]
    return [p for p in _git(repo, *args).split("\0") if p.endswith(KICAD_EXT)]


def merge_base(repo: str, base: str, head: str) -> str:
    return _git(repo, "merge-base", base, "HEAD" if head == "WORKTREE" else head).strip()


def list_files(repo: str, rev: str) -> list[str]:
    if rev == "WORKTREE":
        out = _git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    else:
        out = _git(repo, "ls-tree", "-r", "-z", "--name-only", rev)
    return [p for p in out.split("\0") if p]


@dataclass
class Project:
    directory: str  # repo-relative, posix
    name: str  # stem of the .kicad_pro (or of the lone schematic/board)

    @property
    def schematic(self) -> str:
        return posixpath.join(self.directory, self.name + ".kicad_sch")

    @property
    def pcb(self) -> str:
        return posixpath.join(self.directory, self.name + ".kicad_pcb")


def projects_for(changed: list[str], files_by_rev: list[set[str]]) -> list[Project]:
    """Map changed KiCad files to the projects (``.kicad_pro`` folders) that own them."""
    all_files = set().union(*files_by_rev)
    pros = sorted(p for p in all_files if p.endswith(".kicad_pro"))
    found: dict[tuple[str, str], Project] = {}
    for f in changed:
        d = posixpath.dirname(f)
        best = None
        # The owning project is the .kicad_pro in the same folder or the nearest parent folder.
        for pro in pros:
            pd = posixpath.dirname(pro)
            if d == pd or d.startswith(pd + "/") or pd == "":
                if best is None or len(posixpath.dirname(pro)) > len(posixpath.dirname(best)):
                    best = pro
        if best is not None:
            proj = Project(posixpath.dirname(best), posixpath.splitext(posixpath.basename(best))[0])
        else:
            proj = Project(d, posixpath.splitext(posixpath.basename(f))[0])
        found[(proj.directory, proj.name)] = proj
    return [found[k] for k in sorted(found)]


def export(repo: str, rev: str, files: list[str], dest: str) -> None:
    """Write ``files`` as they are at ``rev`` (or the working tree) under ``dest``."""
    for f in files:
        parts = _safe_parts(f)
        if parts is None:
            continue
        target = os.path.join(dest, *parts)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if rev == "WORKTREE":
            path = os.path.join(repo, *parts)
            if os.path.islink(path) or not os.path.isfile(path):
                continue  # like git show, never follow a link out of the repository
            with open(path, "rb") as src:
                data = src.read()
        else:
            data = _git(repo, "show", f"{rev}:{f}", binary=True)
        with open(target, "wb") as fh:
            fh.write(data)
