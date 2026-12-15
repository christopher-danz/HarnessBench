"""`hlab` command line interface."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import typer
import yaml

app = typer.Typer(help="HarnessLab: compare agent harnesses x models, reproducibly.", no_args_is_help=True)
gateway_app = typer.Typer(help="Model gateway (LiteLLM + hlab front proxy).", no_args_is_help=True)
models_app = typer.Typer(help="Model registry, serving and probes.", no_args_is_help=True)
tasks_app = typer.Typer(help="Tasks and suites.", no_args_is_help=True)
harness_app = typer.Typer(help="Harness plugins.", no_args_is_help=True)
db_app = typer.Typer(help="Results database.", no_args_is_help=True)
metrics_app = typer.Typer(help="Per-run metrics.", no_args_is_help=True)
app.add_typer(gateway_app, name="gateway")
app.add_typer(models_app, name="models")
app.add_typer(tasks_app, name="tasks")
app.add_typer(harness_app, name="harness")
app.add_typer(db_app, name="db")
app.add_typer(metrics_app, name="metrics")

OK, FAIL, WARN = "[ ok ]", "[FAIL]", "[warn]"


def _echo(msg: str) -> None:
    typer.echo(msg)


# --------------------------------------------------------------------------- doctor
@app.command()
def doctor(
    profile: str = typer.Option("legion-8gb", help="Hardware profile"),
    model: str | None = typer.Option(None, help="Also probe this model through the gateway"),
) -> None:
    """Check GPU, Docker, backends, gateway reachability from a harness container, disk and power."""
    from hlab import sysinfo
    from hlab.config.loader import load_profile, load_registry, repo_root
    from hlab.docker_util import docker_client, ensure_networks

    bad = 0

    def check(ok: bool | None, label: str, detail: str = "") -> None:
        nonlocal bad
        tag = OK if ok else (WARN if ok is None else FAIL)
        bad += ok is False
        _echo(f"{tag} {label}{(': ' + detail) if detail else ''}")

    prof = load_profile(profile)
    g = sysinfo.gpu_info()
    check(
        bool(g["gpus"]),
        "nvidia-smi / GPU visible",
        ", ".join(f"{x['name']} {x['memory']}" for x in g["gpus"]) + f" driver {g['driver']} CUDA {g['cuda']}",
    )
    try:
        import pynvml

        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        try:
            pw = f"{pynvml.nvmlDeviceGetPowerUsage(h) / 1000:.1f} W"
        except Exception:
            pw = "power reading unsupported (energy metrics unavailable)"
        check(True, "NVML telemetry", pw)
    except Exception as e:
        check(None, "NVML telemetry", repr(e))
    d = sysinfo.docker_info()
    check(
        bool(d.get("docker")),
        "Docker daemon",
        f"{d.get('docker')} ({d.get('docker_os')})" if d.get("docker") else d.get("error", ""),
    )
    if d.get("docker"):
        try:
            out = docker_client().containers.run(
                "nvidia/cuda:12.4.1-base-ubuntu22.04",
                "nvidia-smi -L",
                remove=True,
                device_requests=[__import__("docker").types.DeviceRequest(count=-1, capabilities=[["gpu"]])],
            )
            check(True, "Docker can run a CUDA container", out.decode().strip().splitlines()[0])
        except Exception as e:
            check(None, "Docker CUDA container (only needed for containerised backends)", repr(e)[:160])
        ensure_networks()
        check(True, "internal Docker network hlab-internal")
    reg = load_registry()
    from hlab.models import backends

    if "ollama" in prof.backends:
        try:
            v = backends._get(f"{backends.OLLAMA_HOST}/api/version")["version"]
            check(True, "Ollama", v)
        except Exception as e:
            check(None, "Ollama", repr(e))
    if "llamacpp" in prof.backends:
        v = backends.llamacpp_version()
        check(
            None if v is None else True,
            "llama-server binary",
            v or "not found (set HLAB_LLAMA_SERVER); ollama models still work",
        )
    for alias, m in reg.models.items():
        if prof.name in m.profiles and m.backend == "ollama":
            ident = backends.model_identity(m)
            params = dict(ln.split(None, 1) for ln in (ident.get("modelfile_params") or "").splitlines() if ln.strip())
            ctx = params.get("num_ctx", "default (!)").strip()
            check(
                "digest" in ident or None,
                f"model {alias}",
                f"{m.ollama_model} {ident.get('quant')} num_ctx={ctx}" if "digest" in ident else "not pulled",
            )
    # gateway reachable from a harness container on the internal network
    from hlab.gateway import manager as gwm

    gw = gwm.gateway_running()
    if gw is None:
        check(None, "gateway", "not running (`hlab gateway up`); container reachability not checked")
    else:
        try:
            out = (
                docker_client()
                .containers.run(
                    "curlimages/curl:latest",
                    ["-s", "-m", "5", gw.internal_url + "/hlab/health"],
                    network="hlab-internal",
                    remove=True,
                )
                .decode()
            )
            check("front" in out, "gateway reachable from harness network", out.strip())
            out2 = (
                docker_client()
                .containers.run(
                    "curlimages/curl:latest",
                    ["-s", "-m", "5", "-o", "/dev/null", "-w", "%{http_code}", "https://example.com"],
                    network="hlab-internal",
                    remove=True,
                )
                .decode()
            )
            check(out2.strip() in ("000", ""), "no internet from harness network", f"http {out2.strip() or 'none'}")
        except Exception as e:
            out = str(e)
            check("000" in out or "exit status" in out, "no internet from harness network", out[:120])
        if model:
            res = backends.probe_via_gateway(gw, model)
            check(res["healthy"], f"probe {model}", json.dumps(res))
    free = sysinfo.disk_free_gb(str(repo_root()))
    check(free > 20, "disk space", f"{free:.0f} GB free")
    ac = sysinfo.on_ac_power()
    if prof.thermal.require_ac_power:
        check(ac if ac is not None else None, "AC power", {True: "on AC", False: "ON BATTERY", None: "unknown"}[ac])
    _echo("")
    _echo("doctor: all required checks passed" if not bad else f"doctor: {bad} check(s) failed")
    raise typer.Exit(1 if bad else 0)


# --------------------------------------------------------------------------- run / resume / report
@app.command()
def run(
    experiment: Path = typer.Argument(..., exists=True, help="Experiment YAML"),
    profile: str | None = typer.Option(None, help="Override the experiment's hardware profile"),
    allow_cloud: bool = typer.Option(False, "--allow-cloud"),
    cooldown: int | None = typer.Option(None, help="Override profile cooldown seconds"),
    skip_ac_check: bool = typer.Option(False, help="Do not require AC power"),
    limit: int | None = typer.Option(None, help="Stop after N runs (for testing)"),
    report: bool = typer.Option(True, help="Build the HTML report afterwards"),
) -> None:
    """Run an experiment (locks it on first run)."""
    from hlab.orchestrator.experiment import run_experiment

    p = run_experiment(
        experiment,
        profile_override=profile,
        allow_cloud=allow_cloud,
        cooldown=cooldown,
        skip_ac_check=skip_ac_check,
        limit=limit,
        log=_echo,
    )
    if report:
        _report(p.exp.id)


@app.command()
def resume(
    experiment_id: str,
    allow_cloud: bool = typer.Option(False, "--allow-cloud"),
    cooldown: int | None = typer.Option(None),
    skip_ac_check: bool = typer.Option(False),
    report: bool = typer.Option(True),
) -> None:
    """Resume an interrupted experiment (skips runs with a complete metrics.json)."""
    from hlab.config.loader import runs_dir
    from hlab.orchestrator.experiment import run_experiment
    from hlab.util import read_json

    exp_dir = runs_dir() / experiment_id
    meta = exp_dir / "experiment.source.yaml"
    if not meta.exists():
        _echo(f"no experiment.source.yaml in {exp_dir}")
        raise typer.Exit(1)
    prof = read_json(exp_dir / "experiment.json")["base_manifest"]["profile"]
    run_experiment(
        meta,
        profile_override=prof,
        allow_cloud=allow_cloud,
        resume=True,
        cooldown=cooldown,
        skip_ac_check=skip_ac_check,
        log=_echo,
    )
    if report:
        _report(experiment_id)


def _report(experiment_id: str) -> None:
    from hlab.report.build import build_report

    out = build_report(experiment_id)
    _echo(f"report: {out}")


@app.command()
def report(
    experiment_id: str,
    out: Path | None = typer.Option(None),
    include: list[str] = typer.Option(
        [], "--include", help="Pool runs of another experiment with identical model/tasks/budgets/seed"
    ),
) -> None:
    """Build the static HTML report for an experiment."""
    from hlab.report.build import build_report

    _echo(f"report: {build_report(experiment_id, out, include=include)}")


# --------------------------------------------------------------------------- gateway
@app.command()
def view(run: str, open_browser: bool = typer.Option(True, "--open/--no-open")) -> None:
    """Trajectory viewer: render one run (folder, <exp>/<run> or run-id prefix) as HTML."""
    from hlab.viewer.view import build_view, resolve_run

    out = build_view(resolve_run(run))
    _echo(f"view: {out}")
    if open_browser:
        import webbrowser

        webbrowser.open(out.resolve().as_uri())


@gateway_app.command("up")
def gateway_up(
    models: list[str] = typer.Argument(None),
    profile: str = "legion-8gb",
    allow_cloud: bool = typer.Option(False, "--allow-cloud"),
    rebuild: bool = False,
) -> None:
    """Start the gateway serving the given models (default: all local models of the profile)."""
    from hlab.config.loader import load_profile, load_registry
    from hlab.gateway import manager as gwm

    prof = load_profile(profile)
    reg = load_registry()
    names = models or [a for a, m in reg.models.items() if prof.name in m.profiles and not m.cloud]
    st = gwm.start_gateway([reg.models[n] for n in names], prof, allow_cloud=allow_cloud, rebuild=rebuild)
    _echo(f"gateway up: {st.url} (harness side {st.internal_url}) models={st.models}")


@gateway_app.command("down")
def gateway_down() -> None:
    from hlab.gateway import manager as gwm

    gwm.stop_gateway()
    _echo("gateway stopped")


@gateway_app.command("status")
def gateway_status() -> None:
    from hlab.gateway import manager as gwm

    st = gwm.gateway_running()
    _echo(json.dumps({"url": st.url, "models": st.models}, indent=2) if st else "gateway not running")


# --------------------------------------------------------------------------- models
@models_app.command("list")
def models_list(profile: str | None = None) -> None:
    from hlab.config.loader import load_registry

    for a, m in load_registry().models.items():
        if profile and profile not in m.profiles:
            continue
        target = m.ollama_model or m.file or m.model_id or ""
        _echo(f"{a:16} {m.backend:9} {target:45} ctx={m.context} profiles={m.profiles}")


@models_app.command("pull")
def models_pull(alias: str) -> None:
    from hlab.config.loader import load_registry
    from hlab.models import backends

    _echo(json.dumps(backends.pull(load_registry().models[alias]), indent=2))


@models_app.command("serve")
def models_serve(alias: str, profile: str = "legion-8gb") -> None:
    """Load the model in its backend and (re)start the gateway serving it."""
    from hlab.config.loader import load_profile, load_registry
    from hlab.gateway import manager as gwm
    from hlab.models import backends

    spec = load_registry().models[alias]
    backends.serve(spec)
    st = gwm.start_gateway([spec], load_profile(profile))
    _echo(f"{alias} served via {st.url}")


@models_app.command("stop")
def models_stop() -> None:
    from hlab.models import backends

    backends.stop(None)
    _echo("model backends stopped")


@models_app.command("probe")
def models_probe(alias: str, profile: str = "legion-8gb") -> None:
    """Health, tokens/sec, tool-call probe and Anthropic-endpoint check via the gateway."""
    from hlab.config.loader import load_profile, load_registry
    from hlab.gateway import manager as gwm
    from hlab.models import backends

    reg = load_registry()
    gw = gwm.gateway_running()
    if gw is None or alias not in gw.models:
        backends.serve(reg.models[alias])
        gw = gwm.start_gateway([reg.models[alias]], load_profile(profile))
    _echo(json.dumps(backends.probe_via_gateway(gw, alias), indent=2))


# --------------------------------------------------------------------------- tasks
@tasks_app.command("list")
def tasks_list(suite: str = "toy") -> None:
    from hlab.tasks.loader import discover

    for t in discover(suite):
        _echo(f"{t.id:40} {t.spec.category:16} {t.spec.difficulty:8} verify={t.spec.verify.type}")


@tasks_app.command("validate")
def tasks_validate(suite: str = typer.Argument("toy"), task_id: str | None = None) -> None:
    """Verifier fails on the untouched workspace and passes on the reference solution."""
    from hlab.tasks.loader import discover
    from hlab.verify.runner import validate_task

    tasks = [t for t in discover(suite) if task_id is None or t.id == task_id]
    bad = 0
    for t in tasks:
        r = validate_task(t.spec, t.dir)
        bad += not r["ok"]
        _echo(
            f"{OK if r['ok'] else FAIL} {t.id}  untouched={r['untouched']['score']:.2f}  "
            f"solution={(r['solution'] or {}).get('score', 0):.2f}  {'; '.join(r['problems'])}"
        )
    _echo(f"{len(tasks) - bad}/{len(tasks)} tasks valid")
    raise typer.Exit(1 if bad else 0)


# --------------------------------------------------------------------------- harness
@harness_app.command("list")
def harness_list() -> None:
    from hlab.harness.base import list_harnesses, load_adapter

    for h in list_harnesses():
        m = load_adapter(h).manifest
        _echo(f"{h:18} {m.version:10} api={m.api:9} {m.source}")


@harness_app.command("new")
def harness_new(name: str) -> None:
    """Scaffold harnesses/<name>/ (manifest, Dockerfile, adapter stub, NOTES.md)."""
    from hlab.config.loader import repo_root

    src = Path(__file__).parent / "harness" / "template"
    dest = repo_root() / "harnesses" / name
    if dest.exists():
        _echo(f"{dest} exists")
        raise typer.Exit(1)
    shutil.copytree(src, dest)
    for p in dest.rglob("*"):
        if p.is_file():
            p.write_text(p.read_text(encoding="utf-8").replace("__NAME__", name), encoding="utf-8")
    _echo(f"scaffolded {dest}. Check the harness's current docs/--help, then edit harness.yaml and Dockerfile.")


@harness_app.command("build")
def harness_build(name: str, nocache: bool = False) -> None:
    from hlab.harness.base import load_adapter

    _echo(f"built {load_adapter(name).build_image(nocache=nocache)}")


@harness_app.command("smoke")
def harness_smoke(
    name: str,
    model: str = typer.Option(..., "--model"),
    profile: str = "legion-8gb",
    repeats: int = 1,
    report: bool = False,
) -> None:
    """Run the harness on 3 toy tasks with one model."""
    import time as _t

    from hlab.config.loader import runs_dir, state_dir
    from hlab.orchestrator.experiment import run_experiment
    from hlab.util import read_json

    exp_id = f"smoke-{name}-{model}-{_t.strftime('%Y%m%d-%H%M%S')}"
    exp = {
        "id": exp_id,
        "profile": profile,
        "seed": 1,
        "harnesses": [name],
        "models": [model],
        "suites": [{"toy": {"ids": ["toy/fix-add-001", "toy/fizzbuzz-001", "toy/hello-file-001"]}}],
        "repeats": repeats,
        "warmup": False,
        "budgets": {"wall_clock_seconds": 600, "max_total_tokens": 150000, "max_model_calls": 40, "max_steps": 40},
    }
    path = state_dir() / f"{exp_id}.yaml"
    path.write_text(yaml.safe_dump(exp))
    run_experiment(path, cooldown=0, skip_ac_check=True, log=_echo)
    ms = [read_json(p) for p in (runs_dir() / exp_id).glob("*/metrics.json") if p.parent.name != "_warmup"]
    ok = sum(m["success"] for m in ms)
    crashed = sum(m["termination_reason"] == "crash" for m in ms)
    _echo(f"smoke {name} x {model}: {ok}/{len(ms)} solved, {crashed} crashed")
    if report:
        _report(exp_id)
    # smoke passes if the harness ran headless end to end and solved at least one toy task
    raise typer.Exit(0 if ok >= 1 and crashed == 0 else 1)


# --------------------------------------------------------------------------- metrics
@metrics_app.command("recompute")
def metrics_recompute(experiment_id: str) -> None:
    """Re-derive gateway/telemetry metrics from the raw run folders (after metric code changes)."""
    from hlab.config.loader import runs_dir
    from hlab.gateway.logparse import parse_gateway_log
    from hlab.store.db import rebuild
    from hlab.telemetry.sampler import summarize
    from hlab.util import read_json, write_json

    n = 0
    for mp in sorted((runs_dir() / experiment_id).glob("*/metrics.json")):
        m = read_json(mp)
        g = {k: v for k, v in parse_gateway_log(mp.parent / "gateway.jsonl").items() if not isinstance(v, list)}
        m.update(g)
        m.update(summarize(mp.parent / "telemetry.csv"))
        write_json(mp, m)
        n += 1
    rebuild()
    _echo(f"recomputed {n} runs; DB rebuilt")


# --------------------------------------------------------------------------- db
@db_app.command("rebuild")
def db_rebuild() -> None:
    from hlab.store.db import rebuild

    _echo(f"rebuilt results DB from run folders: {rebuild()} runs")


def main() -> None:
    try:
        app()
    except Exception as e:  # pragma: no cover - present errors nicely
        if "--debug" in sys.argv or __import__("os").environ.get("HLAB_DEBUG"):
            raise
        typer.echo(f"error: {e}", err=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
