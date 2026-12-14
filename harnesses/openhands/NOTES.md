# OpenHands (CLI): operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 2 | `uv tool install openhands==1.16.0` fails at runtime: the newer SDK it resolves needs `authlib`, which is not declared (we add `--with authlib`). |
| Config complexity | 3 | `LLM_MODEL` / `LLM_BASE_URL` / `LLM_API_KEY` are honoured only with `--override-with-envs`. |
| Headless support | 3 | `--headless --json -f file` works and auto-approves; no step limit flag (the gateway budget enforces it). |
| Documentation quality | 2 | The CLI is marked "no longer actively maintained"; its successor documents no headless mode. |

Observed: 8 background egress attempts per run, from a hard-coded git clone/pull of the public skills
repository (github.com, raw.githubusercontent.com) and a PyPI version check. All were blocked by the
sinkhole (DECISIONS D24).
