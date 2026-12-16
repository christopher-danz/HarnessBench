# Cline (CLI): operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 4 | `npm i -g cline` ships platform binaries; image uses Node 22. |
| Config complexity | 3 | `cline auth -p openai-compatible -k -m -b` once, then `-P openai-compatible -m` per run; default provider is Cline's own service, so `-P` is mandatory. |
| Headless support | 4 | Positional prompt runs one task in yolo mode and exits; `--json` NDJSON events; `CLINE_TRUST_WORKSPACE=1` needed in untrusted folders; no step-limit flag. |
| Documentation quality | 4 | CLI reference and SDK docs are thorough; the provider id for generic endpoints is only clear from the SDK docs. |

Telemetry is on by default; disabled via `DO_NOT_TRACK=1`, `CLINE_TELEMETRY_DISABLED=1` and
`telemetryOptOut` in global-settings.json. The CLI is the headless front end of the Cline SDK (`@cline/sdk`).
Observed background egress (cloud smoke, 2 runs): registry.npmjs.org (4 per run, update check) and
data.cline.bot (3 per run) despite the telemetry opt-outs; both are blocked by the sinkhole and listed as
`background_egress`.
