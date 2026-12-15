# Pi: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 3 | `npm i -g @earendil-works/pi-coding-agent` (the `@mariozechner` package is deprecated); needs Node >= 22.19, newer than Debian's, so the image uses official Node binaries. |
| Config complexity | 4 | One `models.json` with a custom OpenAI-compatible provider; key via `$ENV` interpolation. |
| Headless support | 4 | `pi -p --mode json --offline --no-session`; no step-limit flag (the gateway budget enforces it). |
| Documentation quality | 5 | Thorough docs shipped inside the package (providers, models, configuration); `--offline` documented. |

Observed: ~1.4k-token prompts (read/bash/edit/write tools only), no egress.
