"""Aider adapter: counts the confirmations aider asked (answered by --yes-always) as simulated-user questions."""

import re

from hlab.harness.base import HarnessAdapter, RunContext, TerminationReason

QUESTION_RE = re.compile(r"^(.*\?) \(Y\)es/\(N\)o.*$", re.MULTILINE)


class Adapter(HarnessAdapter):
    def classify(self, ctx: RunContext, exit_code, reason: TerminationReason) -> TerminationReason:
        try:
            out = (ctx.output_dir / "harness_stdout.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return reason
        for q in QUESTION_RE.findall(out):
            ctx.simulated_user.log.append({"question": q.strip(), "answer": "yes (--yes-always)"})
        return reason
