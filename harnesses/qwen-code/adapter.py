"""Qwen Code adapter: writes ~/.qwen/settings.json with telemetry, usage statistics and update checks off."""

import json

from hlab.harness.base import HarnessAdapter, RunContext


class Adapter(HarnessAdapter):
    def prepare(self, ctx: RunContext) -> None:
        settings = {
            "telemetry": {"enabled": False},
            "privacy": {"usageStatisticsEnabled": False},
            "general": {"disableAutoUpdate": True, "disableUpdateNag": True},
            "security": {"auth": {"selectedType": "openai"}},
            # operator adjustment (NOTES.md): the deferred-tool bridge (tool_search + tool_call) and the skill
            # loader confuse small models, which call `tool_call` without `name`; all file/shell tools stay direct
            "tools": {"exclude": ["tool_call", "tool_search", "skill"]},
        }
        ctx.session.put_files("/home/agent/.qwen", {"settings.json": json.dumps(settings, indent=2)})
