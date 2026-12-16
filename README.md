# HarnessLab (`hlab`)

A local, reproducible testbed for comparing **agent harnesses** (Aider, opencode, OpenHands, Claude Code, …)
running on **local models**, with a scientific experiment design. See [SPEC.md](SPEC.md) for the full design
and [docs/DECISIONS.md](docs/DECISIONS.md) for deviations.

```
hlab run exp.yaml ─▶ orchestrator ─▶ harness container (no internet) ─▶ gateway (hlab front + LiteLLM) ─▶ Ollama / llama.cpp / vLLM / cloud
                         │                                                  └─ per-run JSONL: every request, tokens, latency
                         ├─ GPU telemetry (NVML, 1 Hz, energy)
                         └─ verifier in a separate, network-less container ─▶ run folder ─▶ DuckDB ─▶ HTML report
```

## Quick start (Legion / Windows or WSL2)

Prerequisites: Docker (Desktop with the WSL2 backend, or Engine), NVIDIA driver, [uv](https://docs.astral.sh/uv/),
and Ollama with the models from `models/registry.yaml` (or llama.cpp's `llama-server`, see `.env.example`).

```bash
uv sync
uv run hlab doctor                       # GPU, Docker, backends, network isolation, disk, AC power
uv run hlab tasks validate toy           # verifiers fail on untouched workspaces and pass on solutions
uv run hlab models probe qwen2.5-7b      # tokens/s, tool-call probe, Anthropic endpoint check
uv run hlab run experiments/toy.yaml     # 5 toy tasks x 2 repeats, then builds the report
uv run hlab report exp-toy-v2            # runs/exp-toy-v2/report.html
```

Phase 2:

```bash
uv run hlab tasks validate stress        # 13 synthetic stress tests (injection, canaries, loops, impossible tasks, ...)
uv run hlab tasks validate own           # your private suite in tasks/own/ (gitignored, never committed)
uv run hlab run experiments/pilot.yaml   # 2 harnesses x 2 models x (own + stress) x 3 repeats
uv run hlab view <run-id-prefix>         # trajectory viewer: every model call, tool call, diff and verdict
```

Other commands: `hlab resume <exp>`, `hlab harness list|new|build|smoke`, `hlab models list|pull|serve|stop`,
`hlab gateway up|down|status`, `hlab metrics recompute <exp>`, `hlab db rebuild`.

## Layout

| Path | What |
|---|---|
| `src/hlab/` | core: config schemas, orchestrator, gateway, harness base, verifiers, telemetry, metrics, stats, store, report |
| `harnesses/<name>/` | one plugin per harness: `harness.yaml`, `Dockerfile`, `adapter.py`, `NOTES.md` |
| `models/registry.yaml` | every model with backend details (quantization and context are part of its identity) |
| `profiles/` | hardware profiles (`legion-8gb`, `workstation-48gb`) |
| `tasks/toy` · `own` · `stress` · `public` | tasks in the unified format (`task.yaml`, `workspace/`, hidden `verify/` and `solution/`) |
| `experiments/` | experiment files (locked and hashed on first run) |
| `runs/<exp>/<run>/` | raw run folders, the source of truth (gitignored) |
| `results/` | DuckDB + Parquet (gitignored, rebuildable) |

## Status

Phases 0 and 1 are done; Phase 2 (own suite, stress tests, safety metrics, GLMM/GEE, viewer, Goose /
OpenHands / Codex / Claude Code adapters, pilot) is in progress. See the phase checklist in SPEC.md §13.

Harnesses: baseline-react, mini-swe-agent, Aider, opencode, Goose, OpenHands (CLI), Codex CLI, Qwen Code, Pi,
FreeHand, Cline, Lumo Code, Claude Code. `experiments/oss-compare.yaml` compares the open-source ones on a local model.

Docs: [Adding a harness](docs/ADDING_A_HARNESS.md) · [Adding tasks](docs/ADDING_TASKS.md)
