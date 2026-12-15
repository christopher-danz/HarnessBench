"""Cline adapter: telemetry opt-out in ~/.cline/data/settings/global-settings.json."""

import json

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def prepare(self, ctx: RunContext) -> None:
        settings = {"telemetryOptOut": True}
        ctx.session.put_files("/home/agent/.cline/data/settings", {"global-settings.json": json.dumps(settings)})

    def collect_artifacts(self, ctx: RunContext):
        ctx.session.exec_simple("cp -r /home/agent/.cline/data /hlab/artifacts/cline-data 2>/dev/null || true")
        return super().collect_artifacts(ctx)
