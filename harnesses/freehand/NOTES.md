# FreeHand: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 5 | `pip install freehand-ai`; pure Python, no extra system packages. |
| Config complexity | 5 | Flags (`--provider openai-chat --api-base --model --api-key-env`) or one `config.json`; extra network calls (`session_titles`, model catalog) can be switched off. |
| Headless support | 5 | `freehand -p TASK --json`; no approval prompts exist; documented exit codes. |
| Documentation quality | 4 | Clear usage and config docs; alpha (0.1.x), Linux/macOS only, and no sandbox of its own (the container is the sandbox). |

Observed: one `bash` tool and a ~200-word prompt, ~1.1k-token prompts, no egress. Upstream positions it for
frontier models ("with weaker models, traditional harnesses still do better").
