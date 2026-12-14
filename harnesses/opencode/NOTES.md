# opencode: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 4 | `npm i -g opencode-ai`; needs Node in the image. |
| Config complexity | 3 | Custom provider via JSON config; online docs describe a newer schema than 1.19.6 uses. |
| Headless support | 4 | `opencode run --auto --format json`; works fully offline against a custom endpoint. |
| Documentation quality | 3 | CLI flags only discoverable via `--help`; version drift between docs and releases. |
