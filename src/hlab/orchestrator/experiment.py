"""Run a whole experiment: lock, build, group by model, warm-up, execute, cooldown, resume."""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from hlab import sysinfo
from hlab.config.loader import load_experiment, load_profile, load_registry, repo_root, runs_dir
from hlab.config.schemas import Experiment, ModelSpec, Profile
from hlab.gateway import manager as gwm
from hlab.harness.base import HarnessAdapter, load_adapter
from hlab.models import backends
from hlab.orchestrator.execute import execute_run
from hlab.orchestrator.matrix import RunSpec, expand, lock_hash, lock_payload
from hlab.power import keep_awake
from hlab.store import db
from hlab.tasks.loader import LoadedTask, select
from hlab.util import git_sha, read_json, sha256_tree, utcnow_iso, write_json


class ExperimentError(RuntimeError):
    pass


@dataclass
class Prepared:
    exp: Experiment
    profile: Profile
    tasks: list[LoadedTask]
    adapters: dict[str, HarnessAdapter]
    models: dict[str, ModelSpec]
    runs: list[RunSpec]
    lock: dict
    lock_hash: str
    exp_dir: Path
    harness_info: dict = field(default_factory=dict)
    model_info: dict = field(default_factory=dict)


def prepare(exp_path: Path, profile_override: str | None = None, allow_cloud: bool = False) -> Prepared:
    exp = load_experiment(exp_path)
    profile = load_profile(profile_override or exp.profile)
    registry = load_registry()
    tasks = select(exp.suites)
    if not tasks:
        raise ExperimentError("experiment selects no tasks")
    missing = [m for m in exp.models if m not in registry.models]
    if missing:
        raise ExperimentError(f"unknown models: {missing}")
    models = {m: registry.models[m] for m in exp.models}
    for m in models.values():
        if m.cloud or m.backend == "cloud":
            if not (exp.cloud and allow_cloud):
                raise ExperimentError(f"{m.alias} is a cloud model: needs `cloud: true` and --allow-cloud")
            bad = [t.id for t in tasks if not t.spec.cloud_ok]
            if bad:
                raise ExperimentError(f"tasks not cloud_ok but a cloud model is selected: {bad[:5]}")
        elif profile.name not in m.profiles:
            raise ExperimentError(f"model {m.alias} not enabled for profile {profile.name}")
    adapters = {h: load_adapter(h) for h in exp.harnesses}
    harness_info = {
        h: {
            "name": a.manifest.name,
            "version": a.manifest.version,
            "source": a.manifest.source,
            "api": a.manifest.api,
            "dir_hash": sha256_tree(a.harness_dir, exclude=("NOTES.md",)),
        }
        for h, a in adapters.items()
    }
    model_info = {m: backends.model_identity(s) for m, s in models.items()}
    payload = lock_payload(exp, tasks, harness_info, model_info)
    payload["profile"] = profile.name
    h = lock_hash(payload)
    exp_dir = runs_dir() / exp.id
    return Prepared(
        exp, profile, tasks, adapters, models, expand(exp, tasks), payload, h, exp_dir, harness_info, model_info
    )


def check_lock(p: Prepared) -> None:
    lock_file = p.exp_dir / "experiment.lock.json"
    if lock_file.exists():
        prev = read_json(lock_file)
        if prev["hash"] != p.lock_hash:
            raise ExperimentError(
                f"experiment {p.exp.id} is locked with hash {prev['hash'][:12]} but inputs now hash to "
                f"{p.lock_hash[:12]}. Changing anything means a new experiment id."
            )
    else:
        write_json(lock_file, {"hash": p.lock_hash, "locked_at": utcnow_iso(), "payload": p.lock})


def base_manifest(p: Prepared, gw: gwm.GatewayState) -> dict:
    return {
        "hlab_git_sha": git_sha(repo_root()),
        "experiment_hash": p.lock_hash,
        "profile": p.profile.name,
        "gateway": {"litellm_version": gw.litellm_version, "image": gwm.GATEWAY_IMAGE, "config_hash": gw.config_hash},
        "harnesses": {
            h: {**info, "image_tag": p.adapters[h].manifest.image_tag, "image_digest": p.adapters[h].image_digest()}
            for h, info in p.harness_info.items()
        },
        "models": p.model_info,
        "host": {**sysinfo.gpu_info(), **sysinfo.os_info(), **sysinfo.docker_info()},
    }


MAX_SUSPEND_RETRIES = 2


class ProviderAccountError(RuntimeError):
    """The cloud provider refused calls for account reasons (no credit, bad key): stop, do not record."""


# upstream statuses that say nothing about the harness: payment required, unauthorized, forbidden
ACCOUNT_STATUSES = (401, 402, 403)


def provider_account_error(run_dir: Path) -> str | None:
    """Return the provider's message if any model call of the run failed for account reasons."""
    log = run_dir / "gateway.jsonl"
    if not log.exists():
        return None
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("event") == "model_call" and rec.get("status") in ACCOUNT_STATUSES:
            err = (rec.get("response") or {}).get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            return f"HTTP {rec['status']}: {(msg or '')[:300]}"
    return None


def quarantine_run(exp_dir: Path, run_id: str, reason: str = "_suspended") -> Path | None:
    """Move an invalid run folder to <exp>/<reason>/ so `is_complete` no longer sees it."""
    src = exp_dir / run_id
    if not src.exists():
        return None
    dst = exp_dir / reason / f"{run_id}-{int(time.time())}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return dst


def is_complete(run_dir: Path) -> bool:
    return (run_dir / "metrics.json").exists()


def run_experiment(*args, log: Callable[[str], None] = print, **kwargs) -> Prepared:
    """Run (or resume) an experiment while asking the OS not to idle-sleep (D29)."""
    with keep_awake() as awake:
        if not awake:
            log("note: could not ask the OS to stay awake; a host suspend repeats the affected run")
        return _run_experiment(*args, log=log, **kwargs)


def _run_experiment(
    exp_path: Path,
    *,
    profile_override: str | None = None,
    allow_cloud: bool = False,
    resume: bool = False,
    cooldown: int | None = None,
    skip_ac_check: bool = False,
    limit: int | None = None,
    log: Callable[[str], None] = print,
) -> Prepared:
    p = prepare(exp_path, profile_override, allow_cloud)
    if p.exp_dir.exists() and not resume and any(p.exp_dir.glob("*/metrics.json")):
        raise ExperimentError(f"{p.exp_dir} already has runs; use `hlab resume {p.exp.id}`")
    check_lock(p)
    src_copy = p.exp_dir / "experiment.source.yaml"
    if not src_copy.exists():
        shutil.copyfile(exp_path, src_copy)
    if p.profile.thermal.require_ac_power and not skip_ac_check:
        ac = sysinfo.on_ac_power()
        if ac is False:
            raise ExperimentError("profile requires AC power but the machine is on battery")
    cool = p.profile.thermal.cooldown_seconds if cooldown is None else cooldown

    log(f"experiment {p.exp.id}  hash {p.lock_hash[:12]}  runs {len(p.runs)}")
    for a in p.adapters.values():
        log(f"building harness image {a.manifest.image_tag}")
        a.build_image()
    gw = gwm.start_gateway(list(p.models.values()), p.profile, allow_cloud=allow_cloud and p.exp.cloud)
    log(f"gateway up at {gw.url}")
    bm = base_manifest(p, gw)
    write_json(p.exp_dir / "experiment.json", {"experiment": p.exp.model_dump(mode="json"), "base_manifest": bm})
    task_by_id = {t.id: t for t in p.tasks}
    db_path = db.default_db_path()
    done = 0

    for model in p.exp.models:
        block = [r for r in p.runs if r.model == model]
        todo = [r for r in block if not is_complete(p.exp_dir / r.run_id)]
        if limit is not None:
            todo = todo[: max(0, limit - done)]
        if not todo:
            continue
        spec = p.models[model]
        log(f"[{model}] serving model ({len(todo)} runs to do)")
        backends.serve(spec)
        common = dict(
            gw=gw,
            budgets=p.exp.budgets,
            model_context=spec.context,
            base_manifest=bm,
            profile_resources=p.profile.container.model_dump(),
            sim_policy=p.exp.simulated_user_policy,
        )
        if p.exp.warmup:
            w = todo[0]
            log(f"[{model}] warm-up run (discarded): {w.harness} / {w.task_id}")
            execute_run(
                w, task_by_id[w.task_id], p.adapters[w.harness], run_dir=p.exp_dir / "_warmup" / model, **common
            )
        for i, r in enumerate(todo):
            if i and cool:
                time.sleep(cool)
            log(f"[{model}] run {done + 1}: {r.harness} / {r.task_id} / r{r.repeat}")
            for attempt in range(1 + MAX_SUSPEND_RETRIES):
                m = execute_run(r, task_by_id[r.task_id], p.adapters[r.harness], run_dir=p.exp_dir / r.run_id, **common)
                if m["termination_reason"] != "host_suspended":
                    break
                # the host slept mid-run: the run is invalid, keep it for inspection and repeat it (D29)
                quarantine_run(p.exp_dir, r.run_id)
                log(f"    -> host was suspended; repeating the run (attempt {attempt + 2})")
                gwm.restart_gateway(gw)
                backends.reset(spec)
            if m["termination_reason"] == "host_suspended":
                log("    -> host suspended again; run left incomplete (hlab resume repeats it)")
                continue
            account_error = provider_account_error(p.exp_dir / r.run_id)
            if account_error:
                # not a harness result: keep the run aside and stop so later runs are not wasted (D31)
                quarantine_run(p.exp_dir, r.run_id, reason="_account_error")
                raise ProviderAccountError(
                    f"provider refused calls for account reasons ({account_error}). Fix the account "
                    f"(credits / key), then `hlab resume {p.exp.id}`; this run will be repeated."
                )
            db.append_run(db_path, m)
            if m["termination_reason"] in ("timeout", "budget_tokens", "budget_steps", "crash"):
                # make sure no orphaned generation keeps the GPU busy for the next run
                gwm.restart_gateway(gw)
                backends.reset(spec)
            done += 1
            log(
                f"    -> {m['termination_reason']}  success={m['success']}  score={m['score']:.2f}  "
                f"calls={m.get('model_calls')}  tokens={m.get('total_tokens')}  {m['wall_clock_s']:.0f}s"
            )
        backends.stop(spec)
    db.export_parquet(db_path, p.exp.id, p.exp_dir)
    return p
