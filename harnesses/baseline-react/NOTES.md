# baseline-react: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 5 | Part of the repo; stdlib only. |
| Config complexity | 5 | Four CLI flags. |
| Headless support | 5 | Headless only. |
| Documentation quality | 4 | Module docstring plus the manifest. |

Control condition: one `bash` tool and one `write_file` tool, plain ReAct loop, temperature 0,
4096-token completion cap per call, retries only on HTTP 5xx. No planning, no context management.
