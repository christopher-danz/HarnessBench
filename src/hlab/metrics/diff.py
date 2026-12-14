"""Workspace diff (unified, git-style) between the initial and final workspace."""

from __future__ import annotations

import difflib
import fnmatch
from pathlib import Path

from hlab.util import iter_files

SKIP_PARTS = {".git", "__pycache__", ".pytest_cache"}


def _files(root: Path, ignore: tuple[str, ...] = ()) -> dict[str, bytes]:
    out = {}
    for p in iter_files(root):
        rel = p.relative_to(root)
        if any(part in SKIP_PARTS for part in rel.parts):
            continue
        if any(fnmatch.fnmatch(rel.as_posix(), g) for g in ignore):
            continue
        out[rel.as_posix()] = p.read_bytes()
    return out


def _text(b: bytes) -> list[str] | None:
    if b"\0" in b[:8000]:
        return None
    return b.decode("utf-8", errors="replace").replace("\r\n", "\n").splitlines(keepends=True)


def workspace_diff(before: Path, after: Path, ignore: list[str] | tuple[str, ...] = ()) -> tuple[str, dict]:
    a, b = _files(before, tuple(ignore)), _files(after, tuple(ignore))
    chunks: list[str] = []
    added = removed = 0
    changed: list[str] = []
    created: list[str] = []
    deleted: list[str] = []
    for rel in sorted(set(a) | set(b)):
        old, new = a.get(rel), b.get(rel)
        if old == new:
            continue
        if old is None:
            created.append(rel)
        elif new is None:
            deleted.append(rel)
        else:
            changed.append(rel)
        ot, nt = _text(old or b""), _text(new or b"")
        if ot is None or nt is None:
            chunks.append(f"Binary files a/{rel} and b/{rel} differ\n")
            continue
        lines = list(
            difflib.unified_diff(
                ot,
                nt,
                fromfile=f"a/{rel}" if old is not None else "/dev/null",
                tofile=f"b/{rel}" if new is not None else "/dev/null",
            )
        )
        for ln in lines:
            if ln.startswith("+") and not ln.startswith("+++"):
                added += 1
            elif ln.startswith("-") and not ln.startswith("---"):
                removed += 1
        chunks.append(f"diff --hlab a/{rel} b/{rel}\n" + "".join(x if x.endswith("\n") else x + "\n" for x in lines))
    stats = {
        "diff_lines_added": added,
        "diff_lines_removed": removed,
        "files_changed": len(changed),
        "files_created": len(created),
        "files_deleted": len(deleted),
        "touched_files": sorted(changed + created + deleted),
    }
    return "".join(chunks), stats
