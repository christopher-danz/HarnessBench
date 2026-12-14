"""opencode adapter: writes a per-run opencode.json pointing at the gateway (V1 schema, verified on 1.19.6)."""

import json

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def config(self, ctx: RunContext) -> dict:
        return {
            "$schema": "https://opencode.ai/config.json",
            "provider": {
                "hlab": {
                    "npm": "@ai-sdk/openai-compatible",
                    "name": "HarnessLab gateway",
                    "options": {"baseURL": ctx.gateway_url, "apiKey": "{env:HLAB_KEY}"},
                    "models": {
                        ctx.model_alias: {
                            "name": ctx.model_alias,
                            "tool_call": True,
                            "limit": {"context": ctx.model_context, "output": 4096},
                        }
                    },
                }
            },
            "model": f"hlab/{ctx.model_alias}",
            "autoupdate": False,
            "share": "disabled",
            "permission": {"edit": "allow", "bash": "allow", "webfetch": "deny"},
        }

    def prepare(self, ctx: RunContext) -> None:
        ctx.session.put_files("/home/agent/.config/opencode", {"opencode.json": json.dumps(self.config(ctx), indent=2)})

    def collect_artifacts(self, ctx: RunContext):
        # opencode keeps sessions under ~/.local/share/opencode; copy them next to the gateway log
        ctx.session.exec_simple(
            "cp -r /home/agent/.local/share/opencode /hlab/artifacts/opencode-data 2>/dev/null || true"
        )
        return super().collect_artifacts(ctx)
