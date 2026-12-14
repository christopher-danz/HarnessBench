# Codex CLI: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 4 | `npm i -g @openai/codex` ships a static binary; needs Node only for the launcher. |
| Config complexity | 3 | Custom provider in `config.toml`. Only `wire_api = "responses"` is supported, so the proxy must serve the OpenAI Responses API. |
| Headless support | 4 | `codex exec --json --skip-git-repo-check --ephemeral`; its own bwrap sandbox is replaced by `danger-full-access` because the container is the sandbox. |
| Documentation quality | 3 | Config reference is thorough, but there is no documented way to stop startup requests to github.com / chatgpt.com. |

Observed: 3 background egress attempts per run (github.com, api.github.com, chatgpt.com), all blocked
by the sinkhole (DECISIONS D24).
