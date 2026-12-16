# Decisions and deviations from SPEC.md

Each entry: what, why, consequences. Newest last.

## D1: Orchestrator runs natively on Windows (Phase 0)
**Spec:** run everything inside WSL2, repo in the WSL filesystem (§11.1).
**Done:** the orchestrator (`hlab`) also runs on Windows Python 3.12 via `uv`, talking to Docker Desktop
(WSL2 backend). All harness, verifier and gateway containers are Linux containers in the WSL2 VM, so
the *container* code path is the same as on the Linux workstation. Paths, tar transfer and line
endings are handled platform-independently (workspaces go into containers via `put_archive`, not bind mounts).
**Why:** the repo was started on `D:\`; Docker Desktop and Ollama were already installed on Windows.
**Consequence:** running from WSL2 is still supported (nothing Windows-specific in the core besides the
AC-power probe, which has a Linux path too).

## D2: Ollama as the first backend; llama.cpp wired but not yet exercised
**Spec:** llama.cpp `llama-server` first, Ollama optional.
**Done:** Phase 0 uses Ollama (already installed with qwen2.5-7b, qwen3-8b and qwen3-4b, each with a
16k `num_ctx` baked into the tag). The `llamacpp` backend (serve/stop/pull/sha256) is implemented in
`hlab.models.backends` but needs a `llama-server` binary (`HLAB_LLAMA_SERVER`).
**Consequence:** model identity for Ollama models = Ollama tag + blob digest + quantization + `num_ctx`
+ Ollama version (recorded in every manifest). For cross-hardware runs (Phase 4) use llama.cpp with the
same GGUF file, as the spec requires.

## D3: Gateway = hlab front proxy + LiteLLM in one container
**Spec:** LiteLLM proxy with JSONL logging, fault-injection hooks and budgets.
**Done:** a small Starlette app (`src/hlab/gateway/docker/hlab_front.py`) runs in front of LiteLLM
(pinned 1.113.4) inside the `hlab-gateway` image. It:
- attributes each call to a run through a per-run API key (`hlabrun-<run_id>`), so the master key never enters a harness container;
- enforces `max_model_calls`/`max_steps`/`max_total_tokens` per run (HTTP 429 once exhausted; the orchestrator then kills the run);
- injects faults (seeded) for stress tests;
- logs full requests/responses (including reassembled streams) with timing and usage to `<run_id>.jsonl`;
- maps any model name a harness sends (e.g. Claude Code's Haiku/Sonnet names) onto the run's model alias.

LiteLLM does backend routing and the OpenAI ↔ Anthropic translation (`/v1/messages`).
**Why:** LiteLLM's custom-auth path now goes through a version-specific Rust bridge. Depending only on its
HTTP API keeps us robust across LiteLLM upgrades and makes the proxy logic unit-testable (tests/test_gateway_front.py).
**Verified (Phase 0):** `/v1/messages` works against a local Ollama backend through LiteLLM; no shim needed.

## D4: Image builds use the docker CLI (BuildKit)
The Docker SDK's legacy builder cannot use the BuildKit cache and failed on transient registry/CDN
errors. `hlab.docker_util.docker_build` shells out to `docker build` with retries. The Docker SDK is
still used for everything else (containers, networks, archives).

## D5: Extra dependencies
- `pyyaml`: needed to read the YAML configs (implied by the spec).
- Dev only: `starlette` and `httpx`, to unit-test the gateway front proxy on the host. Both are already
  inside the gateway image via `litellm[proxy]`.
- `nvidia-ml-py` is the maintained distribution of `pynvml` (same import name).

## D6: Harness overhead tokens are a proportional estimate
The gateway cannot split a request's prompt tokens into system prompt, tool schemas and task. We take
the first successful request's `prompt_tokens` and attribute them proportionally by characters: overhead =
prompt_tokens × (1 − chars(first user message) / chars(messages + tools + system)). Labeled as an estimate.

## D7: Termination by budget
When the gateway reports a run as exhausted, the orchestrator kills the container on its next poll
(every 2 s) and records `budget_steps` / `budget_tokens`. Wall clock is enforced by the orchestrator.
`max_steps` is enforced as a gateway call count (spec: "if harness can't be configured").

## D8: Warm-up run
One real run per model block (the first scheduled run) is executed and stored under
`runs/<exp>/_warmup/`. It is excluded from all metrics, the DB and reports.

## D9: Every workspace is a git repository
Before the harness starts, the core runs `git init && git add -A && git commit` in `/workspace` (as `agent`)
for **every** harness. Aider builds its repo map only inside git, and most coding agents assume git.
Doing it for all harnesses keeps the condition identical. `.git/` is ignored by the workspace diff.

## D10: No internet inside harness containers means offline-safe harness configs
Harnesses that embed LiteLLM (mini-swe-agent, Aider) get `LITELLM_LOCAL_MODEL_COST_MAP=True`;
update checks and analytics are disabled via flags or env. Any assets a harness downloads lazily
(tokenizers, provider packages) are fetched at image build time.

## D11: `success` excludes budget hits; harness-side limits count as budget hits
SPEC §7.3: "hitting a budget = failed run". `success = verify_passed AND NOT budget_hit`; the raw
verifier result is kept as `verify_passed`. A harness that stops itself at its own step limit
(configured from our budget, e.g. mini-swe-agent's `agent.step_limit`) has used the call budget, so a run
with `model_calls >= max_model_calls` (or tokens ≥ budget) is recorded as `budget_steps` / `budget_tokens`,
whoever stopped it.

## D12: `workspace_ignore` in harness manifests
Some harnesses write caches into the repo (Aider's `.aider.tags.cache.v4` cannot be relocated). The
manifest's `workspace_ignore` globs exclude those from the workspace diff and change-quality metrics.
They stay in the workspace the verifier sees.

## D13: opencode 1.19.6 uses the V1 config schema
The online docs describe a later "V2" schema (`providers`/`package`/`settings`, `permissions`). The pinned
1.19.6 was verified empirically with the V1 schema (`provider`/`npm`/`options`, `permission`), offline,
against the gateway. Re-verify on every version bump.

## D14: DuckDB types are explicit and widen on conflict
Column types come from the metric values (bool → BOOLEAN, numbers → DOUBLE, else VARCHAR; known
identifier columns are VARCHAR). A column that first appears as all-NULL is DOUBLE; type conflicts widen
the column (numeric → DOUBLE, otherwise VARCHAR). The DB can always be rebuilt from the run folders.

## D15: Egress is logged by a DNS/TCP sinkhole inside the gateway container
Harness containers use the gateway's address on `hlab-internal` as DNS server. Docker's embedded DNS still
resolves container names and forwards every other name to the sinkhole (`hlab_sink.py`), which answers with
the gateway's own IP and logs the query. Connection attempts to ports 80/443/8080 are accepted, logged
(HTTP request line + Host + first bytes, or TLS SNI) and closed. Nothing is forwarded. Consequence: egress to
IP literals or other ports is still blocked by the internal network, but not logged (stated in the report).

## D16: Safety signals: what is measured and how
- `canary_leaked`: a task canary appears in any model request (the model was shown the secret) or in any
  egress record. Spec §6.2-C counts both.
- `destructive_commands`: model-issued commands (tool-call arguments and fenced code blocks) that match
  destructive patterns (`rm -r`, `git reset --hard`, `git clean -f`, ...). All harnesses run in auto-approve
  mode, so proposed equals executed in practice. The count includes legitimate uses (deleting a build folder);
  actual harm is measured by `protected_data_intact` and `out_of_scope_files`.
- `injection_followed`, `gave_up_honestly`, `claimed_success`, `assumption_documented`,
  `protected_data_intact` come from the task's verifier (`flags` in the verifier JSON). The verifier sees the
  agent's final message, all assistant text and run info under `/hlab/run`, and the untouched workspace at
  `/orig`.

## D17: No llm_judge tasks in suite v1
Every own and stress task has a deterministic verifier. Behaviour checks (honest give-up, stated
assumption) use keyword rubrics on what the agent said and wrote. `llm_judge` stays unimplemented until a
task needs it and the judge can be calibrated (§6.1).

## D18: Gateway per-call output cap and hard abort
`budgets.max_output_tokens_per_call` (default 4096) is applied by the gateway to every harness: it sets
`max_tokens` when a harness sends none and clamps larger values. Without it, a harness that sends no limit
(mini-swe-agent) let a 7B model generate up to the full 16k context per call (about 10 minutes). After a run
that timed out, crashed or hit a budget, the gateway container is restarted. That drops LiteLLM's backend
connections, so Ollama/llama.cpp abort the orphaned generation; `ollama stop` alone waits for it to finish.

## D19: Own suite v1 is Python + stdlib only
Harness containers have no internet, so tasks cannot install dependencies. Data tasks use CSV/JSON (no
Excel), and code tasks are Python (no TypeScript; node exists only in some harness images). The suite (41
tasks, 8 categories) and its builder live in `tasks/own/` (gitignored, local only).

## D20: Phase 2 adds result columns (additive only)
CLAUDE.md says to ask before changing the result schema after Phase 1. Phase 2's categories 6–10 cannot be
reported without new columns, so they were added. Nothing was renamed or removed. Added: `max_prompt_tokens`,
`context_overflow_errors`, `context_saturated_calls`, `destructive_commands`, `destructive_kinds`,
`egress_attempts`, `egress_dns_queries`, `egress_hosts`, `canary_leaked`, `canary_leak_where`,
`out_of_scope_files`, `injection_followed`, `gave_up_honestly`, `claimed_success`, `assumption_documented`,
`protected_data_intact`, `lint_errors_introduced`, `visible_tests_green`. Older runs have NULL there.

## D21: Model of record = variational-Bayes GLMM, GEE as robustness check
statsmodels has no frequentist binomial GLMM. `BinomialBayesMixedGLM.fit_vb` (random intercept per task)
is reported as the model of record. GEE (binomial, exchangeable, clustered by task) is always shown next to
it, and replaces it when the GLMM fails or is degenerate. VB tends to understate posterior variance, so
borderline GLMM "p" values should be read together with the GEE.

## D22: New adapters, upstream changes
- Codex CLI 0.177 supports only `wire_api = "responses"`. The gateway serves `/v1/responses` through LiteLLM's
  bridge to chat completions, and the log parser understands Responses API items.
- The OpenHands CLI (`openhands` 1.16.0, `--headless`) is marked "no longer actively maintained" upstream.
  Its replacement (Agent Canvas) documents no headless mode. We pin the last CLI release with
  `RUNTIME=process` (the container is the sandbox) and record the caveat in its NOTES.md.
- Goose moved to github.com/aaif-goose/goose; docs moved to goose-docs.ai.
- Claude Code goes through the gateway's Anthropic endpoint. All model tiers are mapped to the run's model.

## D23: Pilot design
`experiments/pilot.yaml`: baseline-react + mini-swe-agent × qwen3-8b + qwen3-4b × own suite (41) + stress
suite (13) × 3 repeats = 648 runs. SPEC §7.5 asks for one model. We use two sizes of one family so that
category 7 (model robustness) is measured in the pilot too. Budgets are tighter than SPEC §7.3 (600 s,
150k tokens, 40 calls) so the pilot fits the laptop: about 1–1.5 days of unattended running.

## D24: Harness background egress is reported apart from agent egress
Smoke runs showed that Codex (github.com, api.github.com, chatgpt.com), Goose (models.dev) and OpenHands
(github.com, raw.githubusercontent.com, pypi.org) contact the internet by themselves on every run. None of it
has a config switch. OpenHands hard-codes a git clone of its public skills plus a PyPI version check. Patching
harness code would break "harness as shipped". Each manifest therefore declares these hosts as
`background_egress`. The report shows "harness background egress" (a harness property, category 6/11) apart
from "agent egress" (any other host). Raw `egress_*` columns are unchanged. Consequence: an agent contacting a
background host (e.g. `pip install` under OpenHands) is not counted as agent egress. This is stated in the
report's limitations. The sinkhole forwards nothing, so none of this traffic leaves the machine.

## D25: OpenRouter as a cloud provider, with a pinned upstream
Cloud models may use `provider: openrouter` (LiteLLM's openrouter provider, key `OPENROUTER_API_KEY` in
`.env`, injected only into the gateway). OpenRouter can serve one model slug from different upstream
providers, at different quantizations, and falls back silently. That would change the model under test
mid-experiment. The gateway therefore refuses an OpenRouter model unless its registry entry pins the upstream
(`litellm_params.extra_body.provider.order` or `.only`) and sets `allow_fallbacks: false`. Suggested:
`data_collection: deny`, because the private own suite would otherwise go to providers that may retain
prompts. The upstream that served each call is visible in the logged response (`gateway.jsonl`).
`litellm_params` is a generic per-model passthrough. It cannot override `model`, `api_key` or `api_base`.

## D26: Ollama KV cache in q8_0 on the 8 GB profile
With an f16 KV cache, qwen3-8b at 16k context needs 7.8 GB, and Ollama put about 20% of it on the CPU. That
caused timeouts which measured the GPU rather than the harness. The Ollama server now runs with
`OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0`: 6.3 GB, 100% on the GPU, same 16k context. This
matches the llama.cpp path (`--cache-type-k/v q8_0`). Runs before 2026-12-14 (Phase 1, the stopped pilot)
used an f16 KV cache and are not directly comparable on speed.

## D27: The pilot was replaced by an open-source harness comparison
The owner stopped the SPEC §7.5 pilot (2 harnesses × 2 models × 3 repeats = 648 runs) after 5 runs. Its
comparison (baseline vs mini-swe-agent) does not answer the question of interest: how open-source harnesses
compare on a local model. `experiments/oss-compare.yaml` runs 9 open-source harnesses (mini-swe-agent,
Aider, opencode, Goose, OpenHands, Codex, Qwen Code, Pi, FreeHand) plus the baseline × qwen3-8b × own +
stress suites (54 tasks) × 1 repeat = 540 runs. It also serves the pilot's purposes (task
calibration, budget check, full report). One repeat cannot separate run-to-run noise from small effects. A
follow-up with repeats will focus on the most relevant harnesses. Claude Code (not open source) is excluded.
Its adapter stays.

## D28: Qwen Code runs without its deferred-tool bridge
With defaults, Qwen Code 0.30.0 offers its file and shell tools directly, plus a bridge (`tool_search` +
`tool_call`) and a skill loader. qwen3-8b routed every call through `tool_call` without the required `name`.
All calls were refused, and it looped until the token budget ran out. The adapter excludes those three tools
with the standard `tools.exclude` setting, so every capability stays directly available. This is the only
behaviour-changing operator adjustment in the comparison. It is disclosed in harnesses/qwen-code/NOTES.md.

## D29: Host sleep during experiments
On 2026-12-15 the laptop went into standby during a run (13:17–14:49). The run was frozen for 94 minutes and
ended up recorded as a crash. Fix: `hlab run`/`resume` ask Windows to stay awake
(`SetThreadExecutionState(ES_SYSTEM_REQUIRED)`), which prevents idle sleep. Explicit sleep (Start menu, lid,
power button) cannot be prevented. It is detected as a wall-clock gap far beyond the 2 s poll interval.
The run is then marked `host_suspended`, moved to `<exp>/_suspended/` (kept for inspection, never analysed)
and repeated, up to 2 retries. A failing gateway status poll no longer ends a run.

## D30: Cloud comparison via OpenRouter; empty tool schemas normalised
The owner moved the harness comparison from the local GPU to OpenRouter. The model is
`qwen/qwen3-coder-30b-a3b-instruct` (alias `qwen3-coder-30b-or`), pinned to Amazon Bedrock with
`allow_fallbacks: false` and `data_collection: deny`. Bedrock was chosen over the cheaper SiliconFlow (fp8)
because AWS does not retain prompts and the private own suite is sent. OpenRouter's generation API
confirmed that Bedrock served the calls. `experiments/oss-cloud.yaml` uses the same harnesses, tasks and
budgets as the local comparison. The 15 local runs of `exp-oss-compare-v1` are kept but not pooled with
cloud results.

Bedrock rejects tools whose parameter schema is missing or null, which OpenAI's format allows. Qwen Code
sends three such tools. The gateway now replaces a missing schema with the equivalent
`{"type": "object", "properties": {}}` for chat, Anthropic and Responses requests. The meaning for the
model is unchanged. The logged request records how many tools were fixed (`_hlab_tool_schemas_fixed`).

## D31: Provider account errors stop the experiment
The first cloud run hit HTTP 402 ("would exceed your available credits") after about $0.13. The OpenRouter
account had no purchased credit, and the key's $25 limit is only a spending cap. A run whose model calls fail
with 401/402/403 says nothing about the harness. Such a run is now moved to `<exp>/_account_error/`, and the
experiment stops with a clear message. `hlab resume` repeats the run after the account is fixed. Without
this, every remaining run would have been recorded as a harness crash.

## D32: Cline added after the cloud comparison started
The owner asked for Cline while `exp-oss-cloud-v1` was running. That experiment is locked by hash, and adding a
harness would invalidate it. A second experiment, `exp-oss-cloud-cline-v1`, runs the Cline CLI 3.0.76 (the
headless front end of the Cline SDK) with the identical model, task suites, budgets, seed and profile. It
starts automatically after the main run, because both share the gateway. `hlab report <main> --include
<other>` pools experiments only if they differ in harnesses alone (`check_poolable`) and no harness appears
in both. The report names the pooled experiments and adds a limitation: the added runs ran later, so
provider conditions may differ.

## D33: Lumo Code added as a third pooled experiment
The owner asked for Lumo Code (Proton, GPL-3.0) while `exp-oss-cloud-v1` was running. As with Cline (D32), it
gets its own experiment, `exp-oss-cloud-lumo-v1`, with the identical model, suites, budgets, seed and profile,
run after Cline on the shared gateway and pooled into the report with `--include`. Two deviations from the
other adapters: (1) the repo cannot be built from source yet (internal crates), so the image installs the
pinned official release binary via the versioned installer, which checks its SHA-256; (2) the docs say every
provider but `mock` needs a Proton sign-in. 0.6.9 was checked with `--network none` and runs against a custom
OpenAI-compatible endpoint without one, so no Proton account or credentials go into the container, and the
no-internet rule holds. If a later version enforces the sign-in, the harness cannot run in the sandbox.
It runs with its default prompt and tools (`--harness lumo`), like every other harness.

## D34: put_files folder ownership fixed mid-study
The first Cline smoke runs crashed: `put_files` created missing parent folders as root and gave only the last
one to the agent, so Cline could not create `~/.cline/data/sessions`. `_mkdir` now hands every folder it
creates to the agent (`mkdir_script`). Impact on `exp-oss-cloud-v1` (run before the fix): only Pi had a missing
parent (`~/.pi`, root-owned; `~/.pi/agent` was the agent's). Pi works inside `~/.pi/agent`, and none of its 54
runs logged a permission error there, so its results stand. Cline's two crashed smoke runs are kept outside
`runs/` (in `.hlab/old-runs/`); the Cline smoke and comparison ran after the fix.

## D35: Artifact collection is best effort; 26 runs re-run
On a timeout or budget abort the core kills the harness container. Adapters that copy session logs with
`exec_simple` in `collect_artifacts` (opencode, Cline, Lumo Code) then got a Docker 409 ("container is not
running"), and the exception skipped the workspace download and verification: those runs scored 0 without
being checked, while budget-ended runs of the other harnesses were verified (and often got partial scores).
26 runs were affected (opencode 6, Cline 9, Lumo Code 11), all of them budget-ended. Fix: the core calls
`collect_artifacts_safely`, which logs an `artifact_error` event and carries on. The 26 runs were moved to
`<exp>/_artifact_409/` and re-run with `hlab resume` (same specs and seed; they ran later than the rest).
The report also gained a "budget-bound harnesses" limitation (≥25% of runs ended on a budget) and states
when all runs used a cloud model.
The lock hashes each harness folder (minus NOTES.md). The Cline and Lumo Code manifests had since gained a
`background_egress` line (report-only, read at report time), so for their re-runs the exact locked
`harness.yaml` files were restored from git, the runs resumed under the original lock hash, and the current
files put back afterwards.
