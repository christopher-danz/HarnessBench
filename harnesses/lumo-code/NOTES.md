# Lumo Code: operator effort (category 11, rated 1-5; 5 = best)

| Criterion | Rating | Notes |
|---|---|---|
| Setup time | 4 | One installer script per pinned release (`.../code/<version>/install.sh`), single static binary, SHA-256 checked; no runtime to install. |
| Config complexity | 4 | Everything on the command line: `--provider openai --base-url --api-key -m`; no config file needed. |
| Headless support | 4 | `-p` one-shot, `--output stream-json` NDJSON events, `--mode yolo`; no step-limit flag; retries a failed endpoint 10 times with backoff. |
| Documentation quality | 3 | Good `--help` and kb docs, but they say a Proton sign-in is required for every provider except `mock`, which 0.6.9 does not enforce for a custom endpoint. |

Open source under GPL-3.0, but the repo depends on crates from Proton's internal registry, so it cannot be built
from source yet; the image installs the official release binary.
Observed egress (54 cloud runs): none by the harness itself. pypi.org attempts in some runs came from the
agent running `pip install`, so they count as agent egress. No Proton host was contacted.
