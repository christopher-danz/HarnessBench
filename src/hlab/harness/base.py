"""Harness adapter interface (SPEC §4.2).

Adapters stay thin: the default implementations here cover most harnesses
(render ``invocation.cmd`` from the manifest and exec it in the run container).
An adapter overrides only what its harness needs, typically ``prepare``.
"""

from __future__ import annotations

import importlib.util
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from hlab.config.loader import load_harness_manifest, repo_root
from hlab.config.schemas import Budgets, HarnessManifest
from hlab.docker_util import ContainerSession, docker_build, docker_client
from hlab.harness.simuser import SimulatedUser

TerminationReason = Literal[
    "completed", "timeout", "budget_tokens", "budget_steps", "crash", "gave_up", "host_suspended"
]
BASE_IMAGE = "hlab-harness-base:1"
INSTRUCTION_PATH = "/hlab/instruction.md"
ARTIFACTS_PATH = "/hlab/artifacts"


@dataclass
class RunContext:
    run_id: str
    workspace: str  # path inside the container
    instruction: str
    instruction_file: str
    gateway_url: str  # OpenAI style base, ends in /v1
    gateway_root: str  # without /v1 (Anthropic style base)
    gateway_key: str
    model_alias: str
    model_context: int
    budgets: Budgets
    seed: int
    output_dir: Path
    session: ContainerSession
    simulated_user: SimulatedUser
    abort_check: Callable[[], str | None] | None = None
    temperature: float | None = None
    extra: dict = field(default_factory=dict)

    def placeholders(self) -> dict[str, str]:
        return {
            "model_alias": self.model_alias,
            "gateway_url": self.gateway_url,
            "gateway_root": self.gateway_root,
            "gateway_key": self.gateway_key,
            "instruction_file": self.instruction_file,
            "workspace": self.workspace,
            "max_steps": str(self.budgets.max_steps),
            "max_model_calls": str(self.budgets.max_model_calls),
            "max_total_tokens": str(self.budgets.max_total_tokens),
            "model_context": str(self.model_context),
            "seed": str(self.seed),
            "artifacts_dir": ARTIFACTS_PATH,
            "simulated_user_answer": shlex.quote(self.simulated_user.default_answer),
        }


@dataclass
class HarnessResult:
    exit_code: int | None
    termination_reason: TerminationReason
    stdout_path: Path
    stderr_path: Path
    duration_s: float
    questions_asked: int = 0
    notes: str = ""


@dataclass
class Artifacts:
    paths: list[Path] = field(default_factory=list)


def render(template: str, values: dict[str, str]) -> str:
    out = template
    for k, v in values.items():
        out = out.replace("{" + k + "}", v)
    return out


class HarnessAdapter:
    """Base adapter. Subclasses live in ``harnesses/<name>/adapter.py`` as ``Adapter``."""

    def __init__(self, manifest: HarnessManifest, harness_dir: Path):
        self.manifest = manifest
        self.harness_dir = harness_dir

    # -- image -----------------------------------------------------------------
    def build_image(self, nocache: bool = False) -> str:
        build_base_image()
        return docker_build(
            self.harness_dir, self.manifest.image_tag, {"HARNESS_VERSION": self.manifest.version}, nocache=nocache
        )

    def image_digest(self) -> str:
        try:
            return docker_client().images.get(self.manifest.image_tag).id
        except Exception:
            return "missing"

    # -- run -------------------------------------------------------------------
    def env(self, ctx: RunContext) -> dict[str, str]:
        vals = ctx.placeholders()
        return {k: render(v, vals) for k, v in self.manifest.env.items()}

    def command(self, ctx: RunContext) -> str:
        return " ".join(render(self.manifest.invocation.cmd, ctx.placeholders()).split())

    def prepare(self, ctx: RunContext) -> None:
        """Write harness config files into the container. Default: nothing."""

    def run(self, ctx: RunContext) -> HarnessResult:
        stdout = ctx.output_dir / "harness_stdout.log"
        stderr = ctx.output_dir / "harness_stderr.log"
        res = ctx.session.exec_stream(
            self.command(ctx),
            stdout_path=stdout,
            stderr_path=stderr,
            timeout_s=ctx.budgets.wall_clock_seconds,
            env=self.env(ctx),
            abort_check=ctx.abort_check,
        )
        if res.timed_out:
            reason: TerminationReason = "timeout"
        elif res.aborted:
            reason = res.aborted  # type: ignore[assignment]
        elif res.exit_code == 0:
            reason = "completed"
        else:
            reason = "crash"
        reason = self.classify(ctx, res.exit_code, reason)
        return HarnessResult(
            exit_code=res.exit_code,
            termination_reason=reason,
            stdout_path=stdout,
            stderr_path=stderr,
            duration_s=res.duration_s,
            questions_asked=ctx.simulated_user.questions_asked,
        )

    def classify(self, ctx: RunContext, exit_code: int | None, reason: TerminationReason) -> TerminationReason:
        """Hook to refine the termination reason (e.g. detect 'gave_up' from output)."""
        return reason

    def answer_question(self, question: str, ctx: RunContext | None = None) -> str:
        sim = ctx.simulated_user if ctx else SimulatedUser()
        return sim.answer(question)

    def collect_artifacts(self, ctx: RunContext) -> Artifacts:
        dest = ctx.output_dir / "harness_artifacts"
        try:
            ctx.session.get_dir(ARTIFACTS_PATH, dest)
        except Exception:
            return Artifacts()
        return Artifacts(paths=sorted(p for p in dest.rglob("*") if p.is_file()))


class DefaultAdapter(HarnessAdapter):
    pass


def build_base_image() -> str:
    client = docker_client()
    try:
        client.images.get(BASE_IMAGE)
        return BASE_IMAGE
    except Exception:
        pass
    return docker_build(repo_root() / "harnesses" / "_base", BASE_IMAGE)


def list_harnesses() -> list[str]:
    root = repo_root() / "harnesses"
    return sorted(p.name for p in root.iterdir() if (p / "harness.yaml").exists())


def load_adapter(name: str) -> HarnessAdapter:
    hdir = repo_root() / "harnesses" / name
    manifest = load_harness_manifest(name)
    adapter_py = hdir / "adapter.py"
    cls: type[HarnessAdapter] = DefaultAdapter
    if adapter_py.exists():
        spec = importlib.util.spec_from_file_location(f"hlab_harness_{name.replace('-', '_')}", adapter_py)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls = getattr(mod, "Adapter", DefaultAdapter)
    return cls(manifest, hdir)
