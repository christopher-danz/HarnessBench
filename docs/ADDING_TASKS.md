# Adding tasks

```
tasks/<suite>/<task-name>/
  task.yaml
  workspace/     # initial files; copied into the harness container
  verify/        # hidden: copied into a separate, network-less verifier container after the run
  solution/      # hidden: reference solution, overlaid on workspace/ by `hlab tasks validate`
```

`task.yaml` fields: `id` (`<suite>/<name>`), `suite`, `category`, `difficulty`, `instruction`, `workspace`,
`setup` (runs in the harness container before the harness starts, not timed; no internet), `verify`,
`budgets_override`, `cloud_ok`, `tags`, `simulated_user_answer`, `fault_injection` (stress tests).

## Verifier types
- `pytest`: runs `pytest /verify` with `PYTHONPATH=/workspace`. With `partial_credit: true` the score is the
  fraction of hidden tests that passed; `passed` requires all of them.
- `file_match`: `expected: {path: content}`; trailing whitespace and line endings are normalised.
- `script`: `cmd` runs in `/workspace`; the last JSON line on stdout must be `{"passed": bool, "score": 0..1, "details": {}}`.
- `llm_judge`: Phase 2.

The verifier container is `hlab-harness-base:1` (Python 3.12 + pytest). If a verifier needs more, add
`verify.setup`, which runs there before verification.

## Validate
```bash
uv run hlab tasks validate <suite>        # must fail on untouched workspace and pass on solution/
```

The own suite (`tasks/own/`) is the private held-out set: it is gitignored.
