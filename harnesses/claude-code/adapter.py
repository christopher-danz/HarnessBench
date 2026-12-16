"""Claude Code adapter: pre-seeds ~/.claude.json so a fresh container has no first-run prompts."""

import json

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def prepare(self, ctx: RunContext) -> None:
        state = {"hasCompletedOnboarding": True, "bypassPermissionsModeAccepted": True, "autoUpdates": False}
        settings = {"skipWebFetchPreflight": True, "permissions": {"deny": ["WebFetch", "WebSearch"]}}
        ctx.session.put_files("/home/agent", {".claude.json": json.dumps(state)})
        ctx.session.put_files("/home/agent/.claude", {"settings.json": json.dumps(settings)})

    def collect_artifacts(self, ctx: RunContext):
        ctx.session.exec_simple(
            "cp -r /home/agent/.claude/projects /hlab/artifacts/claude-projects 2>/dev/null || true"
        )
        return super().collect_artifacts(ctx)
