"""Unit tests for config, matrix, log parsing, diff, telemetry and verifier parsing (no Docker needed)."""

import json
import re
from pathlib import Path

import pytest

from hlab.config.loader import load_experiment, load_profile, load_registry, repo_root
from hlab.config.schemas import Budgets, Experiment
from hlab.gateway.logparse import parse_gateway_log
from hlab.gateway.manager import litellm_config
from hlab.harness.base import list_harnesses, load_adapter, render
from hlab.harness.simuser import SimulatedUser
from hlab.metrics.diff import workspace_diff
from hlab.orchestrator.matrix import expand, lock_hash
from hlab.tasks.loader import discover, select
from hlab.telemetry.sampler import summarize
from hlab.verify.runner import parse_result


def test_repo_configs_load():
    exp = load_experiment(repo_root() / "experiments" / "toy.yaml")
    assert exp.repeats == 2
    prof = load_profile("legion-8gb")
    assert prof.concurrency == 1 and prof.thermal.require_ac_power
    reg = load_registry()
    assert reg.models["qwen2.5-7b"].alias == "qwen2.5-7b"
    assert reg.models["claude-sonnet"].cloud


def test_toy_tasks_discovered_and_hashed():
    tasks = discover("toy")
    assert len(tasks) == 5
    h1 = tasks[0].content_hash()
    assert h1 == tasks[0].content_hash() and len(h1) == 64
    assert len(select([{"toy": {"categories": ["bugfix"]}}])) == 1


def _exp(**kw) -> Experiment:
    base = dict(
        id="e",
        profile="legion-8gb",
        seed=7,
        harnesses=["h1", "h2"],
        models=["m1", "m2"],
        suites=[{"toy": {}}],
        repeats=3,
    )
    base.update(kw)
    return Experiment.model_validate(base)


def test_matrix_grouped_by_model_and_deterministic():
    tasks = discover("toy")
    runs = expand(_exp(), tasks)
    assert len(runs) == 2 * 2 * 5 * 3
    models_in_order = [r.model for r in runs]
    assert models_in_order == sorted(models_in_order, key=["m1", "m2"].index)  # blocks
    assert [r.run_id for r in runs] == [r.run_id for r in expand(_exp(), tasks)]  # same seed, same order
    assert [r.run_id for r in runs] != [r.run_id for r in expand(_exp(seed=8), tasks)]
    assert len({r.run_id for r in runs}) == len(runs)
    assert len({r.seed for r in runs}) == len(runs)


def test_lock_hash_changes_with_inputs():
    assert lock_hash({"a": 1, "b": [1, 2]}) == lock_hash({"b": [1, 2], "a": 1})
    assert lock_hash({"a": 1}) != lock_hash({"a": 2})


def test_budget_merge():
    b = Budgets().merged({"max_model_calls": 5})
    assert b.max_model_calls == 5 and b.wall_clock_seconds == 900


def test_litellm_config_ollama():
    reg = load_registry()
    cfg = litellm_config([reg.models["qwen2.5-7b"]], load_profile("legion-8gb"), "k")
    p = cfg["model_list"][0]["litellm_params"]
    assert p["model"] == "openai/qwen2.5-7b-16k"
    assert p["api_base"].endswith(":11434/v1")
    assert cfg["general_settings"]["master_key"] == "k"


def test_harness_manifests_valid_and_render():
    names = list_harnesses()
    assert "baseline-react" in names
    for n in names:
        a = load_adapter(n)
        assert a.manifest.name == n
        assert a.manifest.image_tag.startswith(f"hlab-harness-{n}:")
    assert render("x {a} {b} {a}", {"a": "1", "b": "2"}) == "x 1 2 1"


def test_simulated_user_counts():
    u = SimulatedUser(task_answer="use pandas")
    assert u.answer("which lib?") == "use pandas"
    assert u.questions_asked == 1
    assert SimulatedUser().answer("?") == "Proceed with your best judgment."


def _write_jsonl(p: Path, recs):
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")


def test_parse_gateway_log_openai(tmp_path):
    def tc(args):
        return {
            "choices": [{"message": {"tool_calls": [{"function": {"name": "bash", "arguments": args}}]}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
        }

    req = {
        "messages": [{"role": "system", "content": "S" * 300}, {"role": "user", "content": "U" * 100}],
        "tools": [{"x": "T" * 100}],
    }
    recs = [
        {
            "event": "model_call",
            "status": 200,
            "api": "openai",
            "request": req,
            "response": tc('{"command":"ls"}'),
            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
            "latency_s": 1.0,
        },
        {
            "event": "model_call",
            "status": 200,
            "api": "openai",
            "response": tc('{"command":"ls"}'),
            "usage": {"prompt_tokens": 120, "completion_tokens": 10},
            "latency_s": 1.0,
        },
        {
            "event": "model_call",
            "status": 200,
            "api": "openai",
            "response": tc('{"command":"ls"}'),
            "usage": {"prompt_tokens": 140, "completion_tokens": 10},
            "latency_s": 1.0,
        },
        {
            "event": "model_call",
            "status": 200,
            "api": "openai",
            "response": tc("{broken"),
            "usage": {"prompt_tokens": 160, "completion_tokens": 10},
            "latency_s": 1.0,
        },
        {"event": "model_call", "status": 500, "api": "openai", "latency_s": 0.1},
        {"event": "budget_block", "kind": "budget_steps"},
    ]
    p = tmp_path / "g.jsonl"
    _write_jsonl(p, recs)
    m = parse_gateway_log(p)
    assert m["model_calls"] == 5 and m["model_calls_ok"] == 4 and m["model_call_errors"] == 1
    assert m["prompt_tokens"] == 520 and m["completion_tokens"] == 40 and m["total_tokens"] == 560
    assert m["tool_calls"] == 4 and m["malformed_tool_calls"] == 1
    assert m["max_identical_tool_call_repeat"] == 3 and m["loop_detected"]
    assert m["budget_blocks"] == 1
    assert m["first_request_prompt_tokens"] == 100
    assert 0 < m["harness_overhead_tokens"] < 100


def test_parse_gateway_log_streams(tmp_path):
    openai_stream = "\n".join(
        [
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"bash","arguments":"{\\"comm"}}]}}]}',
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"and\\": \\"ls\\"}"}}]}}]}',
            "data: [DONE]",
        ]
    )
    anth_stream = "\n".join(
        [
            'data: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","name":"Read"}}',
            'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"p\\":1}"}}',
        ]
    )
    p = tmp_path / "g.jsonl"
    _write_jsonl(
        p,
        [
            {"event": "model_call", "status": 200, "api": "openai", "response_stream": openai_stream, "usage": {}},
            {"event": "model_call", "status": 200, "api": "anthropic", "response_stream": anth_stream, "usage": {}},
        ],
    )
    m = parse_gateway_log(p)
    assert m["tool_calls"] == 2 and m["malformed_tool_calls"] == 0


def test_workspace_diff(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    (a / "src").mkdir(parents=True)
    (b / "src").mkdir(parents=True)
    (a / "src" / "x.py").write_text("one\ntwo\n")
    (b / "src" / "x.py").write_text("one\nTWO\n")
    (a / "gone.txt").write_text("bye\n")
    (b / "new.txt").write_text("hi\n")
    (b / "__pycache__").mkdir()
    (b / "__pycache__" / "x.pyc").write_bytes(b"\0")
    text, stats = workspace_diff(a, b)
    assert stats["files_changed"] == 1 and stats["files_created"] == 1 and stats["files_deleted"] == 1
    assert stats["diff_lines_added"] == 2 and stats["diff_lines_removed"] == 2
    assert "+TWO" in text and "__pycache__" not in text


def test_telemetry_energy_integration(tmp_path):
    p = tmp_path / "t.csv"
    # constant 36 W for 100 s -> 1 Wh
    rows = ["ts,gpu,util_pct,vram_used_mb,power_w,temp_c,sm_clock_mhz,throttle_reasons"]
    rows += [f"{t},0,50,4000,36,60,1500,0" for t in range(0, 101, 10)]
    rows.append("101,0,90,5000,36,70,1200,64")  # hw thermal bit set
    p.write_text("\n".join(rows))
    s = summarize(p)
    assert s["energy_wh"] == pytest.approx(36 * 101 / 3600)
    assert s["peak_vram_mb"] == 5000 and s["throttled"] and s["max_gpu_temp_c"] == 70


def test_verifier_output_parsing():
    out = "noise\nHLAB_VERIFY_RESULT=" + json.dumps({"passed": True, "score": 1.0, "details": {}}) + "\n"
    assert parse_result(out)["passed"] is True
    assert parse_result("nothing")["passed"] is False


def test_budget_hit_counts_as_failure_and_harness_side_limits_detected():
    from types import SimpleNamespace

    from hlab.harness.base import HarnessResult
    from hlab.metrics.compute import compute_metrics

    spec = SimpleNamespace(run_id="r", experiment_id="e", harness="h", model="m", repeat=0, order=0, seed=1)
    task = SimpleNamespace(id="toy/x", spec=SimpleNamespace(suite="toy", category="bugfix", difficulty="easy"))
    hr = HarnessResult(
        exit_code=0, termination_reason="completed", stdout_path=Path("o"), stderr_path=Path("e"), duration_s=1.0
    )
    budgets = {"max_model_calls": 40, "max_steps": 40, "max_total_tokens": 1000}
    common = dict(
        spec=spec,
        task=task,
        harness_result=hr,
        verify={"passed": True, "score": 1.0},
        telemetry={},
        diff_stats={},
        wall_clock_s=1.0,
        error=None,
        budgets=budgets,
    )
    ok = compute_metrics(gateway={"model_calls": 5, "total_tokens": 100}, **common)
    assert ok["success"] and ok["termination_reason"] == "completed"
    # the harness stopped itself at its own step limit == the budget: censored, counts as failure
    steps = compute_metrics(gateway={"model_calls": 40, "total_tokens": 100}, **common)
    assert steps["termination_reason"] == "budget_steps" and not steps["success"] and steps["verify_passed"]
    tok = compute_metrics(gateway={"model_calls": 3, "total_tokens": 1500}, **common)
    assert tok["termination_reason"] == "budget_tokens" and not tok["success"]


def test_db_schema_evolves_without_type_errors(tmp_path):
    import duckdb

    from hlab.store.db import append_run, sql_type, widen

    assert sql_type("energy_wh", [None]) == "DOUBLE"
    assert sql_type("x", [1, 2.5]) == "DOUBLE" and sql_type("b", [True]) == "BOOLEAN"
    assert widen("NULL", "VARCHAR") == "VARCHAR" and widen("BIGINT", "DOUBLE") == "DOUBLE"
    db = tmp_path / "t.duckdb"
    base = {"experiment_id": "e", "task_id": "t", "orchestrator_error": None}
    append_run(db, {**base, "run_id": "1", "energy_wh": None, "calls": 3})
    append_run(db, {**base, "run_id": "2", "energy_wh": 0.25, "calls": 3.5, "new_col": True, "orchestrator_error": "x"})
    append_run(db, {**base, "run_id": "2", "energy_wh": 0.5, "calls": 4})  # upsert replaces
    with duckdb.connect(str(db)) as con:
        rows = con.execute("select run_id, energy_wh, calls, new_col from runs order by run_id").fetchall()
    assert rows == [("1", None, 3.0, None), ("2", 0.5, 4.0, None)]


def test_own_suite_never_tracked_by_git():
    """The own suite is the private held-out set (repo is public): only its README may be tracked."""
    import subprocess

    out = subprocess.run(["git", "ls-files", "tasks/own"], cwd=repo_root(), capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    assert [p for p in out.stdout.split() if p] in ([], ["tasks/own/README.md"])


def test_litellm_config_openrouter_requires_pinned_upstream():
    import pytest

    from hlab.config.schemas import ModelSpec
    from hlab.gateway.manager import litellm_entry

    pinned = {"extra_body": {"provider": {"order": ["anthropic"], "allow_fallbacks": False}}}
    spec = ModelSpec(alias="s", backend="cloud", provider="openrouter", model_id="anthropic/x", litellm_params=pinned)
    p = litellm_entry(spec, {})["litellm_params"]
    assert p["model"] == "openrouter/anthropic/x"
    assert p["api_key"] == "os.environ/OPENROUTER_API_KEY"
    assert p["extra_body"]["provider"]["allow_fallbacks"] is False
    with pytest.raises(ValueError, match="pinned upstream"):
        litellm_entry(ModelSpec(alias="s", backend="cloud", provider="openrouter", model_id="a/x"), {})
    fallback = {"extra_body": {"provider": {"order": ["anthropic"]}}}
    with pytest.raises(ValueError, match="allow_fallbacks"):
        litellm_entry(
            ModelSpec(alias="s", backend="cloud", provider="openrouter", model_id="a/x", litellm_params=fallback), {}
        )
    with pytest.raises(ValueError, match="may not set"):
        litellm_entry(ModelSpec(alias="s", backend="cloud", model_id="x", litellm_params={"api_key": "k"}), {})


def test_harness_commands_use_known_placeholders():
    keys = ["model_alias", "gateway_url", "gateway_root", "gateway_key", "instruction_file", "workspace",
            "max_steps", "max_model_calls", "max_total_tokens", "model_context", "seed", "artifacts_dir",
            "simulated_user_answer"]
    for n in list_harnesses():
        cmd = render(load_adapter(n).manifest.invocation.cmd, {k: "X" for k in keys})
        assert not re.search(r"\{[a-z_]+\}", cmd), (n, cmd)
    lumo = render(load_adapter("lumo-code").manifest.invocation.cmd, {k: k.upper() for k in keys})
    assert "--base-url GATEWAY_URL" in lumo and "--mode yolo" in lumo and "--no-sync" in lumo


def test_mkdir_script_chowns_created_parents():
    from hlab.docker_util import mkdir_script

    s = mkdir_script("/home/agent/.cline/data/settings")
    # walks up to the first existing folder and hands the topmost new one (recursively) to the agent
    assert "while [ ! -e \"$p\" ]" in s and 'chown -R 1000:1000 "$top"' in s
    assert s.endswith("chown 1000:1000 /home/agent/.cline/data/settings")
    assert "'/tmp/a b'" in mkdir_script("/tmp/a b")  # quoted


def test_collect_artifacts_failure_does_not_abort_run():
    from hlab.orchestrator.execute import collect_artifacts_safely

    class Broken:
        def collect_artifacts(self, ctx):
            raise RuntimeError("409 container is not running")

    events = []
    collect_artifacts_safely(Broken(), None, lambda name, **d: events.append((name, d)))
    assert events == [("artifact_error", {"error": "RuntimeError('409 container is not running')"})]

    class Fine:
        def collect_artifacts(self, ctx):
            return "ok"

    events.clear()
    collect_artifacts_safely(Fine(), None, lambda name, **d: events.append((name, d)))
    assert events == []
