"""Locating the repo and loading YAML configs into schemas."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

from hlab.config.schemas import Experiment, HarnessManifest, ModelRegistry, Profile, TaskSpec


@lru_cache(maxsize=1)
def repo_root() -> Path:
    """The HarnessLab root: $HLAB_ROOT, else the nearest parent holding SPEC.md + harnesses/."""
    env = os.environ.get("HLAB_ROOT")
    if env:
        return Path(env).resolve()
    for start in (Path.cwd(), Path(__file__).resolve()):
        for p in [start, *start.parents]:
            if (p / "harnesses").is_dir() and (p / "profiles").is_dir():
                return p
    raise RuntimeError("Cannot find HarnessLab root (set HLAB_ROOT)")


def load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data or {}


def load_as[M: BaseModel](model: type[M], path: Path) -> M:
    return model.model_validate(load_yaml(path))


def load_experiment(path: Path) -> Experiment:
    return load_as(Experiment, path)


def load_profile(name_or_path: str) -> Profile:
    p = Path(name_or_path)
    if not p.suffix:
        p = repo_root() / "profiles" / f"{name_or_path}.yaml"
    return load_as(Profile, p)


def load_registry() -> ModelRegistry:
    return load_as(ModelRegistry, repo_root() / "models" / "registry.yaml")


def load_harness_manifest(name: str) -> HarnessManifest:
    return load_as(HarnessManifest, repo_root() / "harnesses" / name / "harness.yaml")


def load_task(task_dir: Path) -> TaskSpec:
    return load_as(TaskSpec, task_dir / "task.yaml")


def runs_dir() -> Path:
    return Path(os.environ.get("HLAB_RUNS_DIR", repo_root() / "runs"))


def results_dir() -> Path:
    return Path(os.environ.get("HLAB_RESULTS_DIR", repo_root() / "results"))


def state_dir() -> Path:
    d = repo_root() / ".hlab"
    d.mkdir(exist_ok=True)
    return d
