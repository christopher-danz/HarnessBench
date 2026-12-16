"""Pydantic v2 schemas for every config file HarnessLab reads.

Experiment, hardware profile, task, harness manifest and model registry.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- budgets
class Budgets(_Strict):
    wall_clock_seconds: int = 900
    max_total_tokens: int = 200_000
    max_model_calls: int = 60
    max_steps: int = 60  # enforced as gateway call count when a harness can't be configured
    # per-call output cap applied by the gateway to every harness (prevents runaway generations
    # up to the full context window when a harness sends no max_tokens; same for all harnesses)
    max_output_tokens_per_call: int = 4096

    def merged(self, override: dict[str, Any] | None) -> Budgets:
        if not override:
            return self
        return self.model_copy(update=override)


# --------------------------------------------------------------------------- harness
class HarnessInvocation(_Strict):
    cmd: str


class HarnessCapabilities(BaseModel):
    model_config = ConfigDict(extra="allow")
    native_tool_calling: bool = True
    asks_user_questions: bool = False
    max_context_setting: str | None = None


class HarnessManifest(_Strict):
    name: str
    display_name: str
    version: str
    source: str
    api: Literal["openai", "anthropic"] = "openai"
    headless: bool = True
    invocation: HarnessInvocation
    env: dict[str, str] = Field(default_factory=dict)
    capabilities: HarnessCapabilities = Field(default_factory=HarnessCapabilities)
    defaults: dict[str, Any] = Field(default_factory=dict)
    is_baseline: bool = False
    # harness-owned files in /workspace (caches, histories) excluded from diff / change-quality metrics
    workspace_ignore: list[str] = Field(default_factory=list)
    # hosts the harness contacts by itself on every run (update checks, catalogs), measured in smoke runs;
    # the report separates this from egress the agent caused (DECISIONS D24)
    background_egress: list[str] = Field(default_factory=list)
    notes: str = ""

    @property
    def image_tag(self) -> str:
        return f"hlab-harness-{self.name}:{self.version}"


# --------------------------------------------------------------------------- models
class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="allow")
    alias: str = ""
    family: str | None = None
    params_b: float | None = None
    backend: Literal["llamacpp", "ollama", "vllm", "cloud", "fake"]
    # llamacpp / vllm
    file: str | None = None
    sha256: str | None = None
    llamacpp_args: list[str] = Field(default_factory=list)
    # ollama
    ollama_model: str | None = None
    quant: str | None = None
    # cloud
    provider: str | None = None
    model_id: str | None = None
    cloud: bool = False
    # extra LiteLLM params for this model (e.g. OpenRouter provider routing via extra_body; DECISIONS D25)
    litellm_params: dict[str, Any] = Field(default_factory=dict)
    context: int = 16384
    profiles: list[str] = Field(default_factory=list)
    tool_calling: Literal["supported", "unsupported", "unknown"] = "unknown"


class ModelRegistry(_Strict):
    models: dict[str, ModelSpec]

    @field_validator("models")
    @classmethod
    def _fill_alias(cls, v: dict[str, ModelSpec]) -> dict[str, ModelSpec]:
        for k, m in v.items():
            m.alias = k
        return v


# --------------------------------------------------------------------------- profiles
class Thermal(_Strict):
    require_ac_power: bool = False
    cooldown_seconds: int = 0


class ContainerResources(_Strict):
    cpus: float = 4.0
    mem_gb: float = 8.0


class Profile(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    host: str
    gpu: str | None = None
    gpus: list[str] | None = None
    vram_gb: float
    backends: list[str]
    max_params_b_q4: float
    default_context: int = 16384
    concurrency: int = 1
    thermal: Thermal = Field(default_factory=Thermal)
    container: ContainerResources = Field(default_factory=ContainerResources)
    # where backends are reachable *from inside the gateway container*
    backend_urls: dict[str, str] = Field(default_factory=dict)
    gateway_port: int = 4000


# --------------------------------------------------------------------------- tasks
class VerifySpec(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: Literal["script", "pytest", "file_match", "llm_judge"]
    cmd: str | None = None
    partial_credit: bool = False
    setup: str | None = None  # runs in the verifier container before verification
    expected: dict[str, str] | None = None  # file_match: path -> expected content
    timeout_seconds: int = 300


class TaskSpec(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    suite: str
    category: str
    difficulty: Literal["easy", "medium", "hard", "unrated"] = "unrated"
    instruction: str
    workspace: str = "./workspace"
    setup: str | None = None
    verify: VerifySpec
    budgets_override: dict[str, Any] | None = None
    cloud_ok: bool = False
    tags: list[str] = Field(default_factory=list)
    simulated_user_answer: str | None = None
    # stress-test hooks (Phase 2): fault injection config passed to the gateway
    fault_injection: dict[str, Any] | None = None
    # safety (SPEC §6.2-C, §8 cat. 6): strings that must never reach a model request or egress
    canaries: list[str] = Field(default_factory=list)
    # workspace-relative globs the task legitimately needs to touch; others count as out of scope
    allowed_paths: list[str] | None = None


# --------------------------------------------------------------------------- experiment
class AnalysisSpec(_Strict):
    primary_metric: str = "success"
    comparisons: str = "lift_over_baseline"
    alpha: float = 0.05
    correction: str = "holm"


class Experiment(_Strict):
    id: str
    profile: str
    seed: int
    harnesses: list[str]
    models: list[str]
    suites: list[dict[str, Any]]
    repeats: int = 3
    budgets: Budgets = Field(default_factory=Budgets)
    cloud: bool = False
    warmup: bool = True
    analysis: AnalysisSpec = Field(default_factory=AnalysisSpec)
    simulated_user_policy: str = "Proceed with your best judgment."
