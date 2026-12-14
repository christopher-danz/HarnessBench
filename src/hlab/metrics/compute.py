"""Per-run metric computation (SPEC §8). One flat dict per run -> metrics.json + DuckDB row."""

from __future__ import annotations

from typing import Any

from hlab.harness.base import HarnessResult


def compute_metrics(
    *,
    spec,
    task,
    harness_result: HarnessResult | None,
    verify: dict,
    gateway: dict,
    telemetry: dict,
    diff_stats: dict,
    wall_clock_s: float,
    error: str | None,
    gateway_state: dict | None = None,
    harness_is_baseline: bool = False,
) -> dict[str, Any]:
    if harness_result is None:
        reason = "crash"
        exit_code = None
        harness_s = None
        questions = 0
    else:
        reason = harness_result.termination_reason
        exit_code = harness_result.exit_code
        harness_s = harness_result.duration_s
        questions = harness_result.questions_asked
    # a budget block seen by the gateway wins over a generic crash (the harness died of it)
    if reason in ("crash", "completed") and gateway.get("budget_blocks") and gateway_state:
        reason = gateway_state.get("exhausted") or reason
    budget_hit = reason in ("timeout", "budget_tokens", "budget_steps")
    passed = bool(verify.get("passed"))
    m: dict[str, Any] = {
        "run_id": spec.run_id,
        "experiment_id": spec.experiment_id,
        "harness": spec.harness,
        "is_baseline": harness_is_baseline,
        "model": spec.model,
        "task_id": task.id,
        "suite": task.spec.suite,
        "category": task.spec.category,
        "difficulty": task.spec.difficulty,
        "repeat": spec.repeat,
        "order": spec.order,
        "seed": spec.seed,
        # effectiveness
        "success": passed,
        "score": float(verify.get("score") or 0.0),
        # termination / reliability
        "termination_reason": reason,
        "exit_code": exit_code,
        "crashed": reason == "crash",
        "budget_hit": budget_hit,
        "orchestrator_error": error,
        # efficiency
        "wall_clock_s": wall_clock_s,
        "harness_s": harness_s,
        # interaction
        "questions_asked": questions,
        **{k: v for k, v in gateway.items() if not isinstance(v, list)},
        **{k: v for k, v in diff_stats.items() if not isinstance(v, list)},
        "touched_files": ",".join(diff_stats.get("touched_files", [])),
        **telemetry,
    }
    return m
