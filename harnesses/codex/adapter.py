"""Codex CLI adapter: writes $CODEX_HOME/config.toml with a custom provider pointing at the gateway."""

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def config(self, ctx: RunContext) -> str:
        return f'''model_provider = "hlab"
model = "{ctx.model_alias}"
model_context_window = {ctx.model_context}
approval_policy = "never"
sandbox_mode = "danger-full-access"
check_for_update_on_startup = false

[analytics]
enabled = false

[feedback]
enabled = false

[model_providers.hlab]
name = "HarnessLab gateway"
base_url = "{ctx.gateway_url}"
env_key = "HLAB_KEY"
wire_api = "responses"
request_max_retries = 2
'''

    def prepare(self, ctx: RunContext) -> None:
        ctx.session.put_files("/home/agent/.codex", {"config.toml": self.config(ctx)})
