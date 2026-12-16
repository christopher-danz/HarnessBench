"""Lumo Code adapter: keeps the local session log as an artifact; everything else is on the command line."""

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def collect_artifacts(self, ctx: RunContext):
        ctx.session.exec_simple("cp -r /home/agent/.lumo/sessions /hlab/artifacts/lumo-sessions 2>/dev/null || true")
        return super().collect_artifacts(ctx)
