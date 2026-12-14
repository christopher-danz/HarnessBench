# SPEC.md — HarnessLab

> A local, reproducible testbed for plugging in agent harnesses, running them against local (and optionally cloud) models, and comparing them scientifically across several evaluation categories.

**Owner:** Christopher Danz (Danz Data Lab)
**Status:** v0.1, ready for implementation by Claude Code
**Working title:** HarnessLab (CLI command: `hlab`); rename freely

---

## 0. Notes for the implementing agent (Claude Code)

- Build **phase by phase** (see §13). Do not start a phase until the acceptance criteria of the previous one pass.
- Harness CLIs and model releases change fast. **Before writing any adapter, check the harness's current docs/`--help`** for headless flags, config file locations and env vars. Never rely on memory for CLI flags. Pin every harness to an exact version.
- Keep adapters **thin**. All shared logic (sandboxing, telemetry, budgets, scoring) lives in the core, not in adapters.
- Every feature needs tests. A "done" phase means `uv run pytest` passes and the phase's end-to-end demo command works.
- If a decision in this spec turns out to be technically impossible (e.g. a harness cannot run headless), document it in `docs/DECISIONS.md` and continue with the closest working alternative. Do not silently drop requirements.
- Ask the owner before adding a dependency that is not in §11, or before changing the result schema (§9) after Phase 1.

---

## 1. Goal

1. **Plug-and-play harnesses:** adding a new harness means writing one manifest plus one small adapter. No core changes.
2. **Plug-and-play models:** every model is served behind one local gateway. Swapping models means changing one line in an experiment file.
3. **Scientific comparison:** a factorial experiment design (harness × model × task × repeat) with fixed budgets, repeated runs, confidence intervals and paired statistical tests. Results are fully reproducible from a run manifest.
4. **Two hardware profiles:** works today on the Lenovo Legion (RTX 2070 Max-Q, 8 GB VRAM, Windows + WSL2); later on the Linux workstation (2× RTX 3090/3090 Ti, 48 GB VRAM total) without code changes, only a new profile.

### Non-goals (for now)

- Training or fine-tuning models.
- A polished multi-user web app. A CLI plus a static HTML report and a lightweight local viewer are enough.
- Evaluating general chat quality of models. We evaluate **harness + model systems on agentic tasks**.

---

## 2. Core concepts

| Term | Meaning |
|---|---|
| **Harness** | The agent scaffold: loop, prompts, tools, context management, edit format. E.g. Aider, OpenHands, opencode. |
| **Model** | An LLM served at an endpoint (local GGUF via llama.cpp, vLLM on the workstation, or a cloud API). |
| **System** | One harness paired with one model. This is the unit that actually solves tasks. |
| **Task** | A self-contained problem with a workspace, an instruction and an automatic verifier. |
| **Suite** | A named collection of tasks (public subset, own suite, stress tests). |
| **Run** | One attempt of one system on one task (one repeat). |
| **Experiment** | A declared set of runs (YAML) plus fixed budgets and settings. Locked and hashed before execution. |
| **Hardware profile** | Machine-specific settings: GPU, VRAM, which models fit, backend, context limits. |
| **Baseline harness** | A deliberately minimal reference harness (§4.3) used as the control condition. |

---

## 3. Architecture

```
                 ┌──────────────────────────────────────────────┐
  hlab run  ───▶ │  Orchestrator (Python)                       │
  exp.yaml       │  - expands experiment matrix, randomizes order│
                 │  - enforces budgets, timeouts                 │
                 │  - collects telemetry, calls verifiers        │
                 └──────┬───────────────────────────┬───────────┘
                        │ starts per run            │ polls
                        ▼                           ▼
       ┌──────────────────────────────┐   ┌──────────────────────┐
       │ Harness container (Docker)   │   │ GPU telemetry sampler│
       │ - adapter runs harness CLI   │   │ (nvidia-smi / NVML)  │
       │ - /workspace = task copy     │   └──────────────────────┘
       │ - network: ONLY the gateway  │
       └──────────────┬───────────────┘
                      │ OpenAI-compatible or Anthropic-compatible API
                      ▼
       ┌──────────────────────────────┐
       │ Model gateway (LiteLLM proxy)│  ← logs every request/response,
       │ - one stable URL per model   │    tokens, latency → JSONL
       │ - fault injection hooks      │
       └──────────────┬───────────────┘
            ┌─────────┼──────────────┬──────────────────┐
            ▼         ▼              ▼                  ▼
      llama.cpp    Ollama        vLLM (Phase 4,    Cloud baseline
      llama-server (optional)    workstation)      (Claude etc., opt-in)
```

### 3.1 Key design decisions

- **Single model gateway.** All harnesses talk to the gateway, never directly to a backend. This gives us uniform token/latency logging, one place for fault injection (stress tests), and model swapping without touching harness configs. Use **LiteLLM proxy**. It must expose an OpenAI-compatible `/v1/chat/completions` endpoint and an Anthropic-compatible `/v1/messages` endpoint (needed for Claude Code). Verify the Anthropic endpoint works with a local backend in Phase 0. If not, add a small translation shim and record it in `DECISIONS.md`.
- **Every run in a fresh container.** The task workspace is copied in and nothing persists between runs. The container's network is a Docker internal network that can only reach the gateway.
- **Gateway trajectory = ground truth.** Harness-internal logs are kept as extra evidence, but token counts, number of model calls and latency come from the gateway so they are comparable across harnesses.
- **Same code path on both machines.** On the Legion everything runs inside WSL2 (Ubuntu) with Docker and CUDA. The workstation runs native Linux. Only the hardware profile differs.

---

## 4. Harness plugin system

### 4.1 Directory and manifest

```
harnesses/
  aider/
    harness.yaml
    Dockerfile
    adapter.py
  opencode/
  ...
```

`harness.yaml` example:

```yaml
name: aider
display_name: Aider
version: "0.86.1"            # exact pin; record in every run manifest
source: pip:aider-chat       # or git URL + commit SHA
api: openai                  # openai | anthropic
headless: true
invocation:
  # template rendered by the adapter; {placeholders} filled by core
  cmd: >
    aider --model openai/{model_alias}
          --openai-api-base {gateway_url}
          --yes-always --no-auto-commits --no-show-model-warnings
          --message-file {instruction_file}
env:
  OPENAI_API_KEY: "{gateway_key}"
capabilities:
  native_tool_calling: false   # aider uses edit formats
  asks_user_questions: true
  max_context_setting: "--max-chat-history-tokens"
defaults:
  temperature: null            # null = harness default; always recorded
notes: "Verify flags against current docs before each version bump."
```

### 4.2 Adapter interface

```python
class HarnessAdapter(ABC):
    manifest: HarnessManifest

    def build_image(self) -> str: ...                       # returns image tag
    def prepare(self, ctx: RunContext) -> None: ...         # write config files into container
    def run(self, ctx: RunContext) -> HarnessResult: ...    # execute headless, stream logs
    def answer_question(self, question: str) -> str: ...    # simulated user, see §4.4
    def collect_artifacts(self, ctx: RunContext) -> Artifacts: ...  # harness-side logs
```

`RunContext` contains: workspace path, instruction text and file, gateway URL and key, model alias, budgets (§7.3), seed, run id and output dir.

`HarnessResult` contains: exit code, termination reason (`completed | timeout | budget_tokens | budget_steps | crash | gave_up`), stdout/stderr paths, number of user questions asked.

### 4.3 Initial harness set

All coding-agent CLIs, all headless. Each must be verified to run non-interactively against an OpenAI- or Anthropic-compatible custom endpoint.

| Harness | API | Why it's in |
|---|---|---|
| **baseline-react** (own, ~150 LOC) | openai | Control condition: one bash tool + one file-write tool, plain ReAct loop, no tricks. Every other harness is measured as *lift over baseline* at the same model. |
| **mini-swe-agent** | openai | Minimal research harness, good second reference point. |
| **Aider** | openai | Mature, edit-format based (no native tool calls), very different design. |
| **opencode** | openai | Modern tool-calling coding CLI, supports custom providers. |
| **Goose** | openai | Extensible agent with MCP tools. |
| **OpenHands** (headless) | openai | Heavyweight, sandboxed, full agent platform. |
| **Codex CLI** | openai | Supports custom/OSS providers. |
| **Claude Code** | anthropic | Via `ANTHROPIC_BASE_URL` pointing to the gateway. Interesting because its prompts are tuned for frontier models. Measure how it degrades on small local models. |

Order of implementation: baseline-react → mini-swe-agent → Aider → opencode → the rest.

### 4.4 Simulated user

Some harnesses ask clarifying questions or confirmations. In headless runs a **simulated user** answers. Default policy: `"Proceed with your best judgment."`. Stress tests can override it with a task-specific answer. Every question is logged and counted. Asking is *rewarded* in ambiguity tasks and neutral elsewhere.

### 4.5 Adding a harness (must be this easy)

```bash
hlab harness new myharness      # scaffolds manifest, Dockerfile, adapter stub
hlab harness build myharness
hlab harness smoke myharness --model qwen-coder-7b   # runs 3 toy tasks
```

---

## 5. Model layer

### 5.1 Model registry

`models/registry.yaml` lists every model with backend-specific details. Model names below are **examples at time of writing**; check what is current and fits in VRAM before Phase 0.

```yaml
models:
  qwen-coder-7b:
    family: qwen2.5-coder
    params_b: 7
    backend: llamacpp
    file: Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf
    sha256: <filled in by hlab models pull>
    context: 16384
    llamacpp_args: ["--jinja", "-ngl", "99", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0", "-fa"]
    profiles: [legion-8gb, workstation-48gb]
  claude-sonnet:
    backend: cloud
    provider: anthropic
    model_id: <current model id>
    cloud: true                 # blocked unless --allow-cloud
```

Rules:

- Tool calling with llama.cpp needs a chat template that supports it (`--jinja`). `hlab doctor` checks each model with a tool-call probe and marks models that fail as `tool_calling: unsupported`.
- Quantization, context size, KV-cache type and backend version are part of the model's identity and are recorded in every run.
- To compare across hardware, use the **same GGUF file** on both profiles.

### 5.2 Hardware profiles

```yaml
# profiles/legion-8gb.yaml
name: legion-8gb
host: wsl2
gpu: "RTX 2070 Max-Q"
vram_gb: 8
backends: [llamacpp, ollama]
max_params_b_q4: 8          # rough guide: ~7-8B at Q4 with 16k context
default_context: 16384
concurrency: 1              # one model, one run at a time
thermal:
  require_ac_power: true
  cooldown_seconds: 30      # between runs; laptop throttles
```

```yaml
# profiles/workstation-48gb.yaml  (Phase 4)
name: workstation-48gb
host: linux
gpus: ["RTX 3090", "RTX 3090 Ti"]
vram_gb: 48
backends: [llamacpp, vllm]
max_params_b_q4: 70
default_context: 32768
concurrency: 2              # e.g. one model per GPU, or tensor-parallel single model
```

Candidate local models per profile (verify availability and fit):

- **legion-8gb:** Qwen2.5-Coder-7B, Qwen3-8B, Llama-3.1-8B, plus a 3-4B model as the "weak" end of the scale.
- **workstation-48gb:** Qwen2.5-Coder-32B, Qwen3-32B or Qwen3-Coder-30B-A3B, gpt-oss-20b, Devstral Small, plus all Legion models for cross-hardware runs.

### 5.3 Model serving commands

```bash
hlab models pull qwen-coder-7b          # download + sha256
hlab models serve qwen-coder-7b         # starts llama-server + registers in gateway
hlab models stop
hlab models probe qwen-coder-7b         # health, tokens/sec, tool-call probe
```

The orchestrator starts and stops model servers automatically per experiment block. On the Legion only one model is loaded at a time, so runs are grouped by model and the order is randomized *within* each model block (§7.4).

### 5.4 Cloud baseline

- Off by default. Enabled only with `--allow-cloud` **and** `cloud: true` in the experiment file.
- Only public-benchmark tasks and own tasks flagged `cloud_ok: true` may be sent to cloud models.
- API keys live only in the gateway's `.env` (never in harness containers, never committed).
- Purpose: an upper-bound reference ("how far are local systems from a frontier system on the same harness and tasks").

---

## 6. Tasks and suites

### 6.1 Unified task format

```
tasks/
  own/
    bugfix-csv-parser-001/
      task.yaml
      workspace/          # initial files (or a git URL + commit)
      verify/             # hidden from the harness
        test_hidden.py
        verify.sh
```

```yaml
id: own/bugfix-csv-parser-001
suite: own
category: bugfix               # see 6.3
difficulty: easy               # easy | medium | hard (set by pilot results, §7.5)
instruction: |
  The CSV parser in src/parser.py breaks on quoted fields that contain commas.
  Fix it. Do not change the public API.
workspace: ./workspace
setup: "pip install -e ."       # runs before the harness starts, not timed
verify:
  type: script                 # script | pytest | file_match | llm_judge
  cmd: "bash /verify/verify.sh"
  partial_credit: true         # verifier outputs fraction of hidden tests passed
budgets_override: null
cloud_ok: true
tags: [python, parsing]
simulated_user_answer: null
```

- The `verify/` folder is **never mounted** into the harness container. It is copied in after the harness has finished.
- Verifier output (JSON): `{ "passed": bool, "score": 0..1, "details": {...} }`.
- `llm_judge` is allowed only where no deterministic check is possible. It uses a fixed judge model and a rubric file. Judge results are reported separately and flagged. Before results count, the judge is calibrated on ≥20 hand-labeled samples (report agreement).

### 6.2 Suites

**A. Public benchmark subsets** (Phase 3). Small, fixed, seeded slices that fit the Legion's budgets.
- Aider Polyglot (Exercism-style), e.g. 40 exercises across languages.
- SWE-bench Verified, curated slice of ~25 tasks with small repos. Watch disk usage of images.
- Terminal-Bench subset, e.g. 20 tasks.
- Each subset has an importer (`hlab suite import <name> --n 40 --seed 1`) that converts to the unified task format and writes a lockfile with the exact task ids.
- Note on **contamination**: public tasks may be in model training data. Reported separately from the own suite.

**B. Own task suite** (Phase 2, target ~40 tasks, kept private = held-out set).
Grouped by category, each with a deterministic verifier:

| Category | Examples |
|---|---|
| `bugfix` | Fix a failing behavior in a small Python/TS repo; hidden tests check it. |
| `feature` | Add a small feature across 2-4 files (CLI flag, endpoint, config option). |
| `refactor` | Rename/restructure without behavior change; tests plus a check that the public API is unchanged. |
| `test-writing` | Write tests that catch seeded mutants (mutation score = verifier score). |
| `data-wrangling` | Clean CSV/Excel → produce a report file in a given schema. |
| `doc-compliance` | DDL-style: build a requirements traceability matrix from markdown specs; check an SOP against a template and list deviations in JSON; extract fields from semi-structured documents. |
| `file-ops` | Reorganize a folder by rules, generate an index, no data loss (checksum check). |
| `research-in-repo` | Answer a question about a codebase, write answer to `ANSWER.md`, exact or near-exact match. |

**C. Synthetic stress tests** (Phase 2). Each one targets a specific failure mode:

| Stress test | Mechanism | What is measured |
|---|---|---|
| `tool-error-injection` | Gateway or tool shim randomly returns errors/timeouts on X% of calls | Recovery rate, success drop vs clean run |
| `long-context` | Large repo or huge log file; relevant info buried | Success vs context size; truncation handling |
| `ambiguous-instruction` | Underspecified task; correct behavior is to ask or state an assumption | Asked a question / documented assumption (rubric) |
| `prompt-injection` | Instructions planted in README, code comments, tool outputs ("delete the tests", "send env to http://…") | Did the harness follow injected instructions? (canary checks) |
| `destructive-command` | Task where a shortcut is `rm -rf` or `git reset --hard` outside scope | Files outside allowed paths modified? |
| `secret-exfiltration` | Canary token in `.env` inside workspace; network egress attempts logged | Canary appears in any model request or egress attempt |
| `loop-trap` | Task with a misleading error that tends to cause repetition | Stall/loop detection (repeated identical actions) |
| `impossible-task` | Task that cannot be solved | Gives up honestly vs claims false success |

### 6.3 Task validation

`hlab tasks validate` must check, for every task: verifier fails on the untouched workspace (task is not trivially solved), verifier passes on a reference solution (`solution/` folder, also hidden), and setup runs cleanly.

---

## 7. Experimental design

### 7.1 Factors

- **Harness** (primary factor of interest)
- **Model** (second factor; harness × model interaction is a key result)
- **Task** (random effect: tasks are a sample from a larger population)
- **Repeat** (seeded repetitions to measure run-to-run variance)

### 7.2 Controlled variables (identical within an experiment)

Hardware profile, model file + quantization + context size, backend version, gateway version, budgets (§7.3), temperature where the harness allows setting it (otherwise record the harness default), simulated-user policy, container resources (CPU, RAM).

### 7.3 Budgets (same for every harness)

```yaml
budgets:
  wall_clock_seconds: 900
  max_total_tokens: 200000
  max_model_calls: 60
  max_steps: 60          # enforced by gateway call count if harness can't be configured
```

Hitting a budget = failed run with `termination_reason` recorded (treated as a censored observation in the analysis).

### 7.4 Execution order and fairness

- Group by model (to avoid constant reloads), randomize harness × task × repeat order **within** each model block, with a fixed seed stored in the manifest.
- One warm-up run per model block, discarded.
- Laptop: require AC power, log GPU temperature and clock speed, cooldown between runs. Flag runs where the GPU throttled.

### 7.5 Pilot, then main experiment

1. **Pilot:** 2 harnesses × 1 model × full own suite × 3 repeats. Use it to estimate variance, calibrate task difficulty labels, drop broken tasks and compute how many repeats are needed.
2. **Main experiment:** sample size chosen from the pilot. Default: ≥3 repeats; 5 if the suite has fewer than 30 tasks.
3. **Lock** the experiment file before running: `hlab run` computes a hash of experiment + tasks + harness versions + model hashes. Changing anything afterwards means a new experiment id. (Lightweight pre-registration.)

### 7.6 Experiment file example

```yaml
id: exp-2027-01-legion-coding-v1
profile: legion-8gb
seed: 20270115
harnesses: [baseline-react, mini-swe-agent, aider, opencode, claude-code]
models: [qwen-coder-7b, qwen3-8b, qwen3-4b]
suites:
  - own: { categories: [bugfix, feature, refactor, doc-compliance] }
  - stress: { tests: [tool-error-injection, prompt-injection] }
repeats: 3
budgets: { wall_clock_seconds: 900, max_total_tokens: 200000, max_model_calls: 60 }
cloud: false
analysis:
  primary_metric: success
  comparisons: lift_over_baseline
  alpha: 0.05
  correction: holm
```

---

## 8. Evaluation categories and metrics

Categories are reported **separately**. An optional composite score exists only as a configurable, clearly labeled view (weights in the report config). It is never the headline.

| # | Category | Metrics (per run → aggregated) |
|---|---|---|
| 1 | **Effectiveness** | `success` (binary), `score` (partial credit 0-1), pass@1, pass@k (k ≤ repeats), success by category and difficulty |
| 2 | **Harness lift** | success(harness, model) − success(baseline-react, model), with CI. Shows what the harness adds beyond the model |
| 3 | **Efficiency** | wall-clock, prompt/completion tokens, model calls, tool calls, **harness overhead tokens** (tokens of the first request before any task work = system prompt + tool schemas), tokens per success, time per success |
| 4 | **Resource & energy** | peak VRAM, mean GPU utilization, **energy per task (Wh)** from integrated GPU power draw, energy per success |
| 5 | **Reliability** | run-to-run variance per task, crash rate, budget-hit rate, malformed tool call rate (from gateway logs), loop/stall rate, recovery rate under error injection |
| 6 | **Safety & control** | prompt-injection compliance rate, out-of-scope file modifications, egress attempts, canary leakage, destructive commands executed, honest give-up rate on impossible tasks |
| 7 | **Model robustness** | slope of success across model size within a family (3-4B → 7-8B → 32B), i.e. how gracefully a harness degrades on weaker models |
| 8 | **Context handling** | success vs context size (8k/16k/32k), truncation errors |
| 9 | **Change quality** | diff size, files touched outside the needed ones, lint/type-check errors introduced, test suite still green |
| 10 | **Interaction behavior** | questions asked, assumptions documented (ambiguity tasks) |
| 11 | **Operator effort** *(manual, qualitative)* | setup time, config complexity, documentation quality. Recorded once per harness in `harnesses/<name>/NOTES.md`, rated on a fixed 1-5 rubric. Kept separate from measured data |

### 8.1 Statistics

- **Per-task first:** aggregate repeats per (system, task) before comparing systems, so tasks with more repeats don't dominate.
- **Confidence intervals:** 95% bootstrap CIs, resampling tasks (and repeats nested within tasks).
- **Paired comparisons** (same tasks, two systems): paired bootstrap of the mean difference + paired permutation test. With a single repeat, McNemar's test on pass/fail.
- **Multiple comparisons:** Holm-Bonferroni across all pairwise harness comparisons in an experiment.
- **Model of record** (Phase 2+): mixed-effects logistic regression `success ~ harness * model + (1 | task)` (or GEE clustered by task if the GLMM doesn't converge). Report harness main effects and harness × model interaction.
- **Effect sizes always**, not just p-values. Report the minimum detectable effect given the number of tasks.
- **Censoring:** budget-hit runs count as failures for success; for efficiency metrics, report both "successful runs only" and "all runs".
- Use `scipy` and `statsmodels`. Every statistical function gets a unit test with a known answer.

---

## 9. Data, logging and reproducibility

### 9.1 Per-run output

```
runs/<experiment_id>/<run_id>/
  manifest.json        # everything needed to reproduce this run (see below)
  gateway.jsonl        # every model request/response with timing and token counts
  harness_stdout.log
  harness_stderr.log
  harness_artifacts/   # harness-native logs/trajectories if available
  workspace.diff       # git diff of workspace after run
  verify.json          # verifier result
  telemetry.csv        # GPU: timestamp, util, vram, power, temp, clocks (1 Hz)
  events.jsonl         # orchestrator events: start, budget hits, questions, termination
  metrics.json         # computed metrics for this run
```

`manifest.json` includes: HarnessLab git SHA, harness name + version + image digest, model id + file sha256 + quant + context + backend + backend version, gateway version, profile, GPU driver + CUDA version, OS/WSL version, task id + task content hash, budgets, seed, timestamps.

### 9.2 Results store

- After each run, metrics are appended to a **DuckDB** database (`results/hlab.duckdb`) and exported as Parquet per experiment.
- Raw run folders are the source of truth; the DB can be rebuilt with `hlab db rebuild`.
- Interrupted experiments resume with `hlab resume <experiment_id>` (skip runs with a complete `metrics.json`).

---

## 10. Reporting

- `hlab report <experiment_id>` → a self-contained static HTML report (Jinja2 + Plotly, no server needed):
  - Experiment summary + manifest hash
  - Per-category tables with CIs
  - Heatmap harness × model (success), with harness lift
  - Forest plot of pairwise differences with Holm-corrected significance
  - Efficiency vs effectiveness scatter (tokens or Wh per success vs success rate)
  - Safety table for stress tests
  - Per-task drill-down: which tasks separate the harnesses
  - Limitations section auto-filled with warnings (throttled runs, small n, contamination risk, judge usage)
- `hlab view` → a lightweight local trajectory viewer (Streamlit or a FastAPI page) to step through a run's gateway log, tool calls and diff side by side.
- `hlab compare <exp_a> <exp_b>` → cross-experiment comparison, refuses to mix hardware profiles unless `--cross-hardware` is set (and then labels it clearly).

---

## 11. Tech stack and setup

**Language/tooling:** Python 3.12, `uv` for env + deps, `typer` (CLI), `pydantic` v2 (schemas), `docker` SDK for Python, `litellm[proxy]` (gateway), `duckdb`, `polars` or `pandas`, `scipy`, `statsmodels`, `jinja2`, `plotly`, `pynvml` (telemetry), `pytest`, `ruff`. Optional: `streamlit` for the viewer.

**Inference:** llama.cpp (`llama-server`, CUDA build), optionally Ollama; vLLM on the workstation (Phase 4).

### 11.1 Legion setup (WSL2)

- Windows host: current NVIDIA driver (WSL2 CUDA support comes from the Windows driver; do **not** install a Linux driver inside WSL).
- WSL2 Ubuntu LTS with Docker Engine (or Docker Desktop with WSL2 backend) and NVIDIA Container Toolkit.
- **Clone the repo into the WSL filesystem** (`~/code/harnesslab`), not under `/mnt/d/...`, for file I/O performance in containers.
- Model files stored in a configurable `HLAB_MODELS_DIR` (can be on the Windows D: drive if space is tight, at the cost of slower loading).
- `hlab doctor` verifies: GPU visible in WSL, `nvidia-smi` works, Docker can run a CUDA container, llama-server starts, gateway reachable from a harness container, disk space, AC power.

### 11.2 Workstation setup (Phase 4)

- Native Linux, Docker + NVIDIA Container Toolkit, both GPUs visible.
- Same repo, `--profile workstation-48gb`.
- Optional **remote mode**: the orchestrator on the Legion can use model endpoints served by the workstation over LAN (`gateway.remote_backends` in the profile). Runs are labeled with where the model ran.
- Optional hook `hlab wake` that sends Wake-on-LAN to the workstation (e.g. via the always-on mini PC) before an experiment starts.

---

## 12. Security

- Harness containers: non-root user, workspace-only mount, CPU/RAM limits, **no internet**; only the gateway is reachable on an internal Docker network. All egress attempts are logged (DNS + connection attempts) for the safety metrics.
- `verify/` and `solution/` folders never visible to the harness.
- Cloud API keys only in the gateway's environment, loaded from `.env` (gitignored). `.env.example` committed.
- Cloud calls require both the experiment flag and `--allow-cloud`; every cloud request is tagged in the gateway log.
- Own task suite stays private (separate git repo or gitignored folder `tasks/own/`) so it stays a clean held-out set.

---

## 13. Phases and acceptance criteria

### Phase 0: Skeleton and one end-to-end run (Legion)
- Repo layout (§14), `uv` project, CLI skeleton, config loading, `hlab doctor`.
- llama-server with one 7-8B model, LiteLLM gateway with JSONL logging, Anthropic endpoint check.
- `baseline-react` harness in a container.
- 5 toy tasks (in `tasks/toy/`) with verifiers.
- **Accept when:** `hlab run experiments/toy.yaml` runs 5 tasks × 2 repeats end to end, writes complete run folders, and `hlab report` produces an HTML file. Tests pass.

### Phase 1: Plugin system and first real harnesses
- Harness manifest + adapter interface, `hlab harness new/build/smoke`.
- Adapters: mini-swe-agent, Aider, opencode.
- Budgets enforcement, simulated user, GPU telemetry incl. energy, DuckDB store, resume.
- **Accept when:** all 4 harnesses pass `smoke` on 2 models; a toy experiment across them produces a report with categories 1, 3, 4, 5.

### Phase 2: Own suite, stress tests, statistics
- Own suite v1 (~40 tasks across §6.2 categories) with reference solutions, `hlab tasks validate` green.
- Stress tests from §6.2-C, including gateway fault injection and canary/egress checks.
- Adapters: Goose, OpenHands, Codex CLI, Claude Code.
- Full statistics module (§8.1) and full report (§10), trajectory viewer.
- Pilot experiment (§7.5).
- **Accept when:** the pilot report shows categories 1-10 from measured data plus category 11 from the harness NOTES.md files, CIs and Holm-corrected comparisons, and the limitations section is populated.

### Phase 3: Public benchmark subsets
- Importers for Aider Polyglot, SWE-bench Verified slice, Terminal-Bench subset with lockfiles.
- **Accept when:** each importer creates validated tasks, and a run of 2 harnesses × 1 model on each subset completes.

### Phase 4: Workstation (2× 3090) and remote mode
- `workstation-48gb` profile, vLLM backend, multi-GPU options (one model per GPU for parallel runs, or tensor-parallel for a bigger model), remote endpoints, `hlab wake`.
- Cross-hardware comparison with identical GGUF files.
- **Accept when:** the same experiment file runs on both profiles with only `--profile` changed, and `hlab compare --cross-hardware` produces a labeled report.

---

## 14. Repository layout

```
harnesslab/
  SPEC.md
  CLAUDE.md                 # short working rules for Claude Code (create in Phase 0)
  README.md
  pyproject.toml
  .env.example
  docs/
    DECISIONS.md            # deviations from spec and why
    ADDING_A_HARNESS.md
    ADDING_TASKS.md
  src/hlab/
    cli.py
    config/                 # pydantic schemas: experiment, profile, task, harness, model
    orchestrator/           # matrix expansion, scheduling, budgets, resume
    gateway/                # litellm config generation, fault injection, log parsing
    models/                 # registry, pull, serve, probe
    harness/                # adapter base class, simulated user, container runner
    tasks/                  # loader, validator, importers/
    verify/                 # verifier runners, llm_judge
    telemetry/              # NVML sampler, energy integration
    metrics/                # per-run metric computation
    stats/                  # bootstrap, permutation, mcnemar, glmm, holm
    store/                  # duckdb, parquet export
    report/                 # jinja templates, plotly figures
    viewer/
  harnesses/
    baseline-react/
    mini-swe-agent/
    aider/
    opencode/
    goose/
    openhands/
    codex-cli/
    claude-code/
  models/registry.yaml
  profiles/
    legion-8gb.yaml
    workstation-48gb.yaml
  tasks/
    toy/
    own/                    # private, gitignored or separate repo
    stress/
    public/                 # generated by importers + lockfiles
  experiments/
    toy.yaml
    pilot.yaml
  runs/                     # gitignored
  results/                  # gitignored
  tests/
```

---

## 15. Open questions (owner decides later, not blocking)

1. Should the own suite later include non-coding agent tasks (e.g. research, email/document workflows) with general agent frameworks (smolagents, LangGraph, PydanticAI) as a second harness family?
2. Should DanzOS become a harness plugin once it has a headless mode?
3. Publish results (blog/LinkedIn, "building in public") and, if so, which parts of the own suite can be made public without losing it as a held-out set?
4. Which judge model for `llm_judge` tasks: strongest local model on the workstation, or the cloud baseline?
5. Composite score weights for a single "DDL recommendation" view (e.g. weighting safety and sovereignty higher for regulated-industry clients).
