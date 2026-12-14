# Claude Code: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 4 | `npm i -g @anthropic-ai/claude-code`; needs Node in the image. Pre-seeding `~/.claude.json` skips onboarding prompts. |
| Config complexity | 4 | Environment variables only (`ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, model tier mapping); every tier must point at the run's model. |
| Headless support | 5 | `claude -p --output-format stream-json --verbose --dangerously-skip-permissions --max-turns N`; no startup egress observed when non-essential traffic is disabled. |
| Documentation quality | 4 | Headless mode, CLI reference and env vars are documented; local-model use via a proxy is not an official path. |

Observed: the system prompt and tool schemas take ~15.6k tokens per call. With a 16k local context almost
every call is saturated, so results on small local models mostly measure that overhead.
