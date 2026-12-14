# mini-swe-agent: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 5 | `pip install`; one env var to skip the first-run wizard. |
| Config complexity | 4 | Layered `-c key=value` overrides; the default config must be passed explicitly once you override. |
| Headless support | 4 | `-y --exit-immediately`; prompt_toolkit needs a real console on Windows (irrelevant in containers). |
| Documentation quality | 4 | Clear docs + readable source (~100 LOC agent). |
