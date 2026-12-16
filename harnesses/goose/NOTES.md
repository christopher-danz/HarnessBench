# Goose: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 4 | Official installer script with a pinned version; single static binary. The project moved to github.com/aaif-goose/goose. |
| Config complexity | 4 | Environment variables only (`GOOSE_PROVIDER`, `OPENAI_HOST`, `OPENAI_BASE_PATH`, `GOOSE_CONTEXT_LIMIT`). |
| Headless support | 5 | `goose run --no-session --with-builtin developer --max-turns N -i file`; no prompts. |
| Documentation quality | 3 | Env vars documented; docs moved to goose-docs.ai; the models.dev catalog fetch has no switch. |

Observed: one background request to models.dev per run, blocked by the sinkhole (DECISIONS D24).
