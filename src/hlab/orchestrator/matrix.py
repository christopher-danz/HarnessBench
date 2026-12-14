"""Experiment matrix expansion, ordering and locking (SPEC §7.4, §7.5)."""

from __future__ import annotations

import random
from dataclasses import dataclass

from hlab.config.schemas import Experiment
from hlab.tasks.loader import LoadedTask
from hlab.util import canonical_json, sha256_text


@dataclass(frozen=True)
class RunSpec:
    experiment_id: str
    harness: str
    model: str
    task_id: str
    repeat: int
    order: int  # global execution position
    seed: int  # per-run seed derived from experiment seed

    @property
    def run_id(self) -> str:
        h = self.harness.replace("/", "_")
        t = self.task_id.replace("/", "__")
        return f"{self.model}--{h}--{t}--r{self.repeat}"


def derive_seed(exp_seed: int, *parts: object) -> int:
    return int(sha256_text(canonical_json([exp_seed, *parts]))[:8], 16)


def expand(exp: Experiment, tasks: list[LoadedTask]) -> list[RunSpec]:
    """Group by model (in declared order); randomize harness x task x repeat within each block."""
    rng = random.Random(exp.seed)
    out: list[RunSpec] = []
    for model in exp.models:
        block = [(h, t.id, r) for h in exp.harnesses for t in tasks for r in range(exp.repeats)]
        rng.shuffle(block)
        for h, tid, r in block:
            out.append(RunSpec(exp.id, h, model, tid, r, len(out), derive_seed(exp.seed, model, h, tid, r)))
    return out


def lock_payload(exp: Experiment, tasks: list[LoadedTask], harness_info: dict, model_info: dict) -> dict:
    """Everything that, if changed, must produce a new experiment id."""
    return {
        "experiment": exp.model_dump(mode="json"),
        "tasks": {t.id: t.content_hash() for t in tasks},
        "harnesses": harness_info,
        "models": model_info,
    }


def lock_hash(payload: dict) -> str:
    return sha256_text(canonical_json(payload))
