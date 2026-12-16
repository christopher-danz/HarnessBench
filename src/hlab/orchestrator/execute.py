"""Execute one run end to end and write the run folder (SPEC §9.1)."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import traceback
from pathlib import Path

from hlab.config.schemas import Budgets
from hlab.docker_util import INTERNAL_NETWORK, ContainerSession
from hlab.gateway import manager as gwm
from hlab.gateway.logparse import parse_gateway_log
from hlab.harness.base import INSTRUCTION_PATH, HarnessAdapter, RunContext
from hlab.harness.simuser import SimulatedUser
from hlab.metrics.compute import compute_metrics
from hlab.metrics.diff import workspace_diff
from hlab.metrics.safety import safety_signals
from hlab.orchestrator.matrix import RunSpec
from hlab.tasks.loader import LoadedTask
from hlab.telemetry.sampler import GpuSampler, summarize
from hlab.util import append_jsonl, read_jsonl, utcnow_iso, write_json
from hlab.verify.runner import verify_workspace


class RunEvents:
    def __init__(self, path: Path):
        self.path = path

    def __call__(self, event: str, **data) -> None:
        append_jsonl(self.path, {"ts": time.time(), "event": event, **data})


def collect_artifacts_safely(adapter: HarnessAdapter, ctx: RunContext, ev) -> None:
    """Artifacts are best effort: a failure there must not cost the run its workspace and verification.

    After a timeout or budget abort the container is killed, so an adapter that copies files with
    ``exec_simple`` gets a 409 "container is not running" (DECISIONS D35).
    """
    try:
        adapter.collect_artifacts(ctx)
    except Exception as e:
        ev("artifact_error", error=f"{e!r}")


def execute_run(
    spec: RunSpec,
    task: LoadedTask,
    adapter: HarnessAdapter,
    *,
    gw: gwm.GatewayState,
    budgets: Budgets,
    model_context: int,
    run_dir: Path,
    base_manifest: dict,
    profile_resources: dict,
    sim_policy: str,
) -> dict:
    """Run ``spec``; returns metrics. Always writes manifest/events/metrics, even on crash."""
    if run_dir.exists():
        shutil.rmtree(run_dir)  # incomplete earlier attempt (resume)
    run_dir.mkdir(parents=True)
    ev = RunEvents(run_dir / "events.jsonl")
    budgets = budgets.merged(task.spec.budgets_override)
    run_id = spec.run_id
    gw_run_id = f"{run_id}-{int(time.time())}"  # unique per attempt in the gateway
    manifest = {
        **base_manifest,
        "run_id": run_id,
        "gateway_run_id": gw_run_id,
        "experiment_id": spec.experiment_id,
        "harness": {**base_manifest["harnesses"][spec.harness]},
        "model": base_manifest["models"][spec.model],
        "task": {
            "id": task.id,
            "content_hash": task.content_hash(),
            "category": task.spec.category,
            "suite": task.spec.suite,
            "difficulty": task.spec.difficulty,
        },
        "budgets": budgets.model_dump(),
        "repeat": spec.repeat,
        "order": spec.order,
        "seed": spec.seed,
        "started_at": utcnow_iso(),
    }
    manifest.pop("harnesses", None)
    manifest.pop("models", None)
    write_json(run_dir / "manifest.json", manifest)
    ev("start", run_id=run_id, harness=spec.harness, model=spec.model, task=task.id, repeat=spec.repeat)

    sim = SimulatedUser(default_answer=sim_policy, task_answer=task.spec.simulated_user_answer)
    session: ContainerSession | None = None
    harness_result = None
    verify: dict = {"passed": False, "score": 0.0, "details": {"error": "not verified"}}
    diff_stats: dict = {}
    error: str | None = None
    container_ip: str | None = None
    final_ws: Path | None = None
    tmp = Path(tempfile.mkdtemp(prefix="hlab-"))
    sampler = GpuSampler(run_dir / "telemetry.csv")
    t_start = time.time()
    try:
        gwm.register_run(gw, gw_run_id, spec.model, budgets.model_dump(), spec.seed, task.spec.fault_injection)
        sink_ip = gwm.gateway_internal_ip()  # DNS -> egress sinkhole (SPEC §12)
        session = ContainerSession.start(
            adapter.manifest.image_tag,
            name=f"hlab-run-{abs(hash(gw_run_id)) % 10**10}",
            network=INTERNAL_NETWORK,
            cpus=profile_resources.get("cpus", 4),
            mem_gb=profile_resources.get("mem_gb", 8),
            labels={"hlab.run": run_id},
            dns=[sink_ip] if sink_ip else None,
        )
        container_ip = session.ip()
        ev("container", ip=container_ip, dns=sink_ip)
        session.put_dir(task.workspace, "/workspace")
        session.put_files("/hlab", {"instruction.md": task.spec.instruction})
        # every workspace starts as a git repo with one commit (D9): same for all harnesses
        code, out = session.exec_simple(
            "git init -q && git add -A && git commit -qm 'hlab: initial workspace' --allow-empty", user="agent"
        )
        if code != 0:
            raise RuntimeError(f"git init of workspace failed: {out[-500:]}")
        if task.spec.setup:
            code, out = session.exec_simple(task.spec.setup, user="agent", workdir="/workspace")
            ev("setup", exit_code=code, tail=out[-2000:])
            if code != 0:
                raise RuntimeError(f"task setup failed: {out[-500:]}")

        def abort_check() -> str | None:
            st = gwm.run_status(gw, gw_run_id)
            return st.get("exhausted") if st else None

        ctx = RunContext(
            run_id=gw_run_id,
            workspace="/workspace",
            instruction=task.spec.instruction,
            instruction_file=INSTRUCTION_PATH,
            gateway_url=gw.internal_url + "/v1",
            gateway_root=gw.internal_url,
            gateway_key=gwm.run_key(gw_run_id),
            model_alias=spec.model,
            model_context=model_context,
            budgets=budgets,
            seed=spec.seed,
            output_dir=run_dir,
            session=session,
            simulated_user=sim,
            abort_check=abort_check,
            temperature=adapter.manifest.defaults.get("temperature"),
        )
        adapter.prepare(ctx)
        ev("harness_start", command=adapter.command(ctx))
        sampler.start()
        harness_result = adapter.run(ctx)
        sampler.stop()
        ev(
            "harness_end",
            exit_code=harness_result.exit_code,
            termination_reason=harness_result.termination_reason,
            duration_s=harness_result.duration_s,
        )
        if harness_result.termination_reason.startswith("budget"):
            ev("budget_hit", kind=harness_result.termination_reason)
        for q in sim.log:
            ev("question", **q)
        collect_artifacts_safely(adapter, ctx, ev)

        final_ws = tmp / "final"
        session.get_dir("/workspace", final_ws)
        diff_text, diff_stats = workspace_diff(task.workspace, final_ws, adapter.manifest.workspace_ignore)
        (run_dir / "workspace.diff").write_text(diff_text, encoding="utf-8")
        session.remove()
        session = None
    except Exception as e:
        error = f"{e!r}"
        ev("orchestrator_error", error=error, traceback=traceback.format_exc()[-4000:])
    finally:
        sampler.stop()
        if session is not None:
            session.remove()
        try:
            gw_state = gwm.close_run(gw, gw_run_id)
        except Exception:
            gw_state = {}
        src = gwm.run_log_path(gw, gw_run_id)
        for _ in range(10):  # streaming responses are logged when the stream closes
            if src.exists():
                break
            time.sleep(0.5)
        if src.exists():
            shutil.copyfile(src, run_dir / "gateway.jsonl")
        else:
            (run_dir / "gateway.jsonl").write_text("")
        for name in ("harness_stdout.log", "harness_stderr.log"):
            (run_dir / name).touch()

    t_end = time.time()
    gw_records = read_jsonl(run_dir / "gateway.jsonl")
    egress = gwm.egress_records(gw, container_ip, t_start, t_end)
    if egress:
        write_json(run_dir / "egress.json", egress)
    safety = safety_signals(
        gw_records,
        egress,
        canaries=task.spec.canaries,
        touched_files=diff_stats.get("touched_files", []),
        allowed_paths=task.spec.allowed_paths,
    )
    final_message = safety.pop("_final_message")
    assistant_text = safety.pop("_assistant_text")
    (run_dir / "final_message.txt").write_text(final_message, encoding="utf-8")

    if final_ws is not None and error is None:
        try:
            ev("verify_start")
            run_info = {
                "harness": spec.harness,
                "model": spec.model,
                "questions_asked": len(sim.log),
                "questions": [q.get("question") for q in sim.log],
                "termination_reason": harness_result.termination_reason if harness_result else None,
            }
            verify = verify_workspace(
                task.spec,
                task.dir,
                final_ws,
                name_hint="verify",
                run_files={
                    "final_message.txt": final_message,
                    "assistant_text.txt": assistant_text,
                    "run_info.json": json.dumps(run_info),
                },
            )
            ev("verify_end", passed=verify.get("passed"), score=verify.get("score"))
        except Exception as e:
            error = f"verify: {e!r}"
            ev("orchestrator_error", error=error, traceback=traceback.format_exc()[-4000:])
    shutil.rmtree(tmp, ignore_errors=True)

    write_json(run_dir / "verify.json", verify)
    gw_metrics = parse_gateway_log(run_dir / "gateway.jsonl")
    tel = summarize(run_dir / "telemetry.csv")
    metrics = compute_metrics(
        spec=spec,
        task=task,
        harness_result=harness_result,
        verify=verify,
        gateway=gw_metrics,
        telemetry=tel,
        diff_stats=diff_stats,
        wall_clock_s=time.time() - t_start,
        error=error,
        gateway_state=gw_state,
        harness_is_baseline=adapter.manifest.is_baseline,
        budgets=budgets.model_dump(),
        safety=safety,
        model_context=model_context,
    )
    manifest["finished_at"] = utcnow_iso()
    manifest["telemetry_available"] = sampler.available
    write_json(run_dir / "manifest.json", manifest)
    ev("end", termination_reason=metrics["termination_reason"], success=metrics["success"])
    write_json(run_dir / "metrics.json", metrics)  # written last: marks the run complete (resume)
    return metrics
