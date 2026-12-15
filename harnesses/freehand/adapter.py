"""FreeHand adapter: writes $FREEHAND_HOME/config.json (step cap, context, no extra network calls)."""

import json

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def config(self, ctx: RunContext) -> dict:
        return {
            "provider": "openai-chat",
            "api_base": ctx.gateway_url,
            "model": ctx.model_alias,
            "api_key_env": "HLAB_KEY",
            "max_turns": ctx.budgets.max_steps,
            "context_window": ctx.model_context,
            "session_titles": "off",  # would cost one extra model call per run
            "model_catalog_url": None,  # no models.dev fetch
            "unbounded_connection_retries": False,
        }

    def prepare(self, ctx: RunContext) -> None:
        ctx.session.put_files("/home/agent/.freehand", {"config.json": json.dumps(self.config(ctx), indent=2)})

    def collect_artifacts(self, ctx: RunContext):
        ctx.session.exec_simple(
            "cp -r /home/agent/.freehand/sessions /hlab/artifacts/freehand-sessions 2>/dev/null || true"
        )
        return super().collect_artifacts(ctx)
