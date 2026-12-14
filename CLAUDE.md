# Working rules for Claude Code (HarnessLab)

- SPEC.md is the source of truth. Build phase by phase (§13); a phase is done when `uv run pytest` passes
  and the phase's end-to-end demo command works.
- Deviations go in `docs/DECISIONS.md` (what, why, consequence). Never silently drop a requirement.
- Ask the owner before adding a runtime dependency not listed in SPEC §11, or before changing the
  result schema (`metrics.json` / DuckDB columns, SPEC §9) after Phase 1.
- Harness CLIs change fast: check the harness's current docs / `--help` before writing or bumping an
  adapter. Pin exact versions in `harness.yaml`.
- Keep adapters thin. Sandboxing, budgets, telemetry, scoring and logging live in the core
  (`src/hlab`), never in adapters.
- Every feature needs tests; every stats function needs a known-answer test.
- Token counts, call counts and latency come from the gateway log (`gateway.jsonl`), not from harness logs.
- Never mount `verify/` or `solution/` into a harness container. Harness containers get no internet:
  only `hlab-internal`, where the gateway is the only peer.
- Cloud keys only in `.env` (gitignored), injected into the gateway container only.
- Commands: `uv run pytest -q`, `uv run ruff check src tests`, `uv run hlab doctor`.
- Windows note: the orchestrator runs on Windows or WSL2; all containers are Linux. Keep paths
  `pathlib`-based and move files into containers via tar (`ContainerSession.put_dir`), not bind mounts.
