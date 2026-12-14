"""Adapter for __NAME__. Keep it thin: override only what the harness needs."""

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def prepare(self, ctx: RunContext) -> None:
        # Write harness config files into the container if the harness needs them, e.g.
        # ctx.session.put_files("/home/agent/.config/__NAME__", {"config.json": "..."})
        pass
