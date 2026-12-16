# Qwen Code: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 4 | `npm i -g @qwen-code/qwen-code`; large package (slow image build). |
| Config complexity | 3 | Endpoint via flags (`--auth-type openai --openai-base-url --openai-api-key`); `~/.qwen/settings.json` for telemetry and tools. |
| Headless support | 4 | Positional prompt, `--approval-mode yolo`, `-o stream-json`, `--max-session-turns`. No startup egress observed. |
| Documentation quality | 3 | Headless and auth documented; the deferred-tool bridge and its settings are not. |

**Operator adjustment (disclosed):** with defaults, qwen3-8b called the deferred-tool bridge `tool_call` with
another tool's arguments but no `name`. Every call was refused, and it looped until the token budget ran out
(0/3 smoke tasks). The adapter excludes `tool_call`, `tool_search` and `skill` via the standard
`tools.exclude` setting. All file and shell tools remain directly available (2/3 smoke tasks after the change).
