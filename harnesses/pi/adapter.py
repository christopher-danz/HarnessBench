"""Pi adapter: registers the gateway as a custom OpenAI-compatible provider in <agent-dir>/models.json."""

import json

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def config(self, ctx: RunContext) -> dict:
        return {
            "providers": {
                "hlab": {
                    "baseUrl": ctx.gateway_url,
                    "api": "openai-completions",
                    "apiKey": "$HLAB_KEY",
                    "models": [{"id": ctx.model_alias, "contextWindow": ctx.model_context, "maxTokens": 4096}],
                }
            }
        }

    def prepare(self, ctx: RunContext) -> None:
        ctx.session.put_files("/home/agent/.pi/agent", {"models.json": json.dumps(self.config(ctx), indent=2)})
