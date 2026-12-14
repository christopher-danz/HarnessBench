"""Task discovery and suite selection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hlab.config.loader import load_task, repo_root
from hlab.config.schemas import TaskSpec
from hlab.util import sha256_text, sha256_tree


@dataclass(frozen=True)
class LoadedTask:
    spec: TaskSpec
    dir: Path

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def workspace(self) -> Path:
        return (self.dir / self.spec.workspace).resolve()

    def content_hash(self) -> str:
        """Hash of task.yaml + workspace + verify + solution (what the run depends on)."""
        parts = [
            (self.dir / "task.yaml").read_text(encoding="utf-8").replace("\r\n", "\n"),
            sha256_tree(self.workspace),
            sha256_tree(self.dir / "verify"),
            sha256_tree(self.dir / "solution"),
        ]
        return sha256_text("|".join(parts))


def tasks_root() -> Path:
    return repo_root() / "tasks"


def discover(suite: str) -> list[LoadedTask]:
    root = tasks_root() / suite
    if not root.exists():
        return []
    out = [LoadedTask(load_task(p.parent), p.parent) for p in sorted(root.rglob("task.yaml"))]
    return sorted(out, key=lambda t: t.id)


def select(suites: list[dict]) -> list[LoadedTask]:
    """Resolve the experiment ``suites`` block, e.g.
    ``[{"toy": {}}, {"own": {"categories": [bugfix]}}, {"stress": {"tests": [...]}}]``.
    """
    chosen: dict[str, LoadedTask] = {}
    for entry in suites:
        if isinstance(entry, str):
            entry = {entry: {}}
        for suite, filt in entry.items():
            filt = filt or {}
            for t in discover(suite):
                if filt.get("categories") and t.spec.category not in filt["categories"]:
                    continue
                if filt.get("tests") and not any(t.id.split("/")[-1].startswith(x) for x in filt["tests"]):
                    continue
                if filt.get("ids") and t.id not in filt["ids"]:
                    continue
                if filt.get("difficulty") and t.spec.difficulty not in filt["difficulty"]:
                    continue
                chosen[t.id] = t
    return sorted(chosen.values(), key=lambda t: t.id)


def find_task(task_id: str) -> LoadedTask:
    suite = task_id.split("/")[0]
    for t in discover(suite):
        if t.id == task_id:
            return t
    raise KeyError(task_id)
