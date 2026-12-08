"""Which GitHub repos are cloned on this machine, and where.

Scans root directories a few levels deep for git checkouts and reads each one's
``origin`` remote, giving ``{"owner/name": local_path}``. Plain file reads, no
``git`` subprocess, so a scan of a few hundred checkouts takes well under a second.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from fnmatch import fnmatch
from pathlib import Path

#: How many directory levels below each root to look for checkouts.
DFLT_MAX_DEPTH = 3
_SKIP = {"node_modules", ".venv", "venv", "__pycache__", "site-packages", ".git"}
_GITHUB_REMOTE = re.compile(
    r"\s*url\s*=\s*\S*github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?\s*$"
)
_SECTION = re.compile(r"\s*\[")
_ORIGIN_SECTION = re.compile(r'\s*\[remote\s+"origin"\]')


def origin_repo_id(config_text: str) -> str | None:
    """The ``owner/name`` of the ``origin`` remote in a ``.git/config``, if on GitHub.

    >>> origin_repo_id('[remote "origin"]\\n\\turl = git@github.com:i2mint/ir.git\\n')
    'i2mint/ir'
    >>> origin_repo_id('url = https://github.com/thorwhalen/learny\\n')
    'thorwhalen/learny'

    Another remote (a fork's ``upstream``) is someone else's repository:

    >>> origin_repo_id(
    ...     '[remote "upstream"]\\n\\turl = https://github.com/them/lib\\n'
    ...     '[remote "origin"]\\n\\turl = https://example.org/me/lib.git\\n'
    ... ) is None
    True
    """
    in_origin = True  # a bare fragment with no section header is taken as origin's
    for line in config_text.splitlines():
        if _SECTION.match(line):
            in_origin = bool(_ORIGIN_SECTION.match(line))
        elif in_origin:
            m = _GITHUB_REMOTE.match(line)
            if m:
                return f"{m.group(1)}/{m.group(2)}"
    return None


def _config_file(checkout: Path) -> Path | None:
    """The git config of the checkout at ``checkout``, or None if it is not one.

    ``.git`` is a directory in a plain clone, and a ``gitdir: ...`` file in a linked
    worktree (whose config is the main clone's, named by ``commondir``) or a submodule.
    """
    git_dir = checkout / ".git"
    try:
        if git_dir.is_file():
            pointer = git_dir.read_text(errors="replace").strip()
            if not pointer.startswith("gitdir:"):
                return None
            git_dir = checkout / pointer.removeprefix("gitdir:").strip()
            common = git_dir / "commondir"
            if common.is_file():
                git_dir = git_dir / common.read_text(errors="replace").strip()
        config = git_dir / "config"
        return config if config.is_file() else None
    except OSError:
        return None


def local_clones(
    roots: Iterable[str | Path], *, max_depth: int = DFLT_MAX_DEPTH
) -> dict[str, str]:
    """``{"owner/name" (lowercased): path}`` for git checkouts under ``roots``.

    A linked worktree is reported only when its main clone is not under ``roots``.
    """
    found: dict[str, str] = {}
    linked: dict[str, str] = {}  # worktrees and submodules: ``.git`` is a file

    def walk(d: Path, depth: int):
        cfg = _config_file(d)
        if cfg is not None:
            rid = origin_repo_id(cfg.read_text(errors="replace"))
            if rid:
                target = linked if (d / ".git").is_file() else found
                target.setdefault(rid.lower(), str(d))
        if depth >= max_depth:
            return
        try:
            subdirs = [e for e in os.scandir(d) if e.is_dir(follow_symlinks=False)]
        except OSError:
            return
        for e in subdirs:
            if e.name not in _SKIP and not e.name.startswith("."):
                walk(Path(e.path), depth + 1)

    for root in roots:
        walk(Path(root).expanduser(), 0)
    return {**linked, **found}


def excluded_clones(
    clones: Mapping[str, str],
    patterns: Iterable[str],
    *,
    roots: Iterable[str | Path] = (),
) -> set[str]:
    """Ids of ``clones`` whose path matches a pattern, absolute or root-relative.

    >>> excluded_clones({"o/a": "/p/q/a", "o/b": "/p/t/b"}, ["q/*"], roots=["/p"])
    {'o/a'}
    """
    patterns = list(patterns)
    if not patterns:
        return set()
    roots = [Path(r).expanduser() for r in roots]

    def candidates(path: str):
        yield path
        for root in roots:
            try:
                yield Path(path).relative_to(root).as_posix()
            except ValueError:
                pass

    return {
        rid
        for rid, path in clones.items()
        if any(fnmatch(c, p) for c in candidates(path) for p in patterns)
    }
