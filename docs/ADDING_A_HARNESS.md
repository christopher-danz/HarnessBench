# Adding a harness

```bash
uv run hlab harness new myharness         # scaffolds harnesses/myharness/
uv run hlab harness build myharness
uv run hlab harness smoke myharness --model qwen2.5-7b   # 3 toy tasks, exits non-zero on failure
```

## 1. Check the current docs first
Look up the harness's headless / non-interactive mode, how to point it at a custom OpenAI- or
Anthropic-compatible base URL, where it reads config files, and which env vars it honours. Use the
installed version's `--help`, not memory. Pin the exact version.

## 2. `harness.yaml`
- `version`: exact pin. Passed to the Dockerfile as the `HARNESS_VERSION` build arg and recorded in every run.
- `api`: `openai` (harness gets `{gateway_url}` = `http://hlab-gateway:4000/v1`) or `anthropic`
  (`{gateway_root}` = `http://hlab-gateway:4000`, e.g. for `ANTHROPIC_BASE_URL`).
- `invocation.cmd`: the headless command. Placeholders: `{model_alias} {gateway_url} {gateway_root}
  {gateway_key} {instruction_file} {workspace} {max_steps} {max_model_calls} {max_total_tokens}
  {model_context} {seed} {artifacts_dir} {simulated_user_answer}`.
- `env`: environment variables (same placeholders). The key is a per-run key; the gateway maps it to the run
  and the model, so whatever model name the harness sends is served by the run's model.

## 3. `Dockerfile`
`FROM hlab-harness-base:1` (Python 3.12, git, bash, pytest, non-root user `agent`, `/workspace`).
Install the harness as `agent`. The container gets no internet at run time: install everything at build time.

## 4. `adapter.py` (optional)
Subclass `hlab.harness.base.HarnessAdapter` as `Adapter`. Usually you only override:
- `prepare(ctx)`: write config files into the container (`ctx.session.put_files(dir, {name: text})`);
- `classify(ctx, exit_code, reason)`: e.g. detect `gave_up` from the output;
- `collect_artifacts(ctx)`: if the harness writes trajectories somewhere other than `/hlab/artifacts`.

Budgets, wall clock, telemetry, verification and logging are handled by the core. Do not reimplement them.

## 5. `NOTES.md`
Operator-effort ratings (category 11): setup time, config complexity, headless support, docs quality (1-5).
