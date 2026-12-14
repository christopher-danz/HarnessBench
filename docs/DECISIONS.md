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
