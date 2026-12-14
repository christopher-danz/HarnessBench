"""Simulated user (SPEC §4.4): answers harness questions during headless runs."""

from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_POLICY = "Proceed with your best judgment."


@dataclass
class SimulatedUser:
    default_answer: str = DEFAULT_POLICY
    task_answer: str | None = None
    log: list[dict] = field(default_factory=list)

    @property
    def questions_asked(self) -> int:
        return len(self.log)

    def answer(self, question: str) -> str:
        ans = self.task_answer or self.default_answer
        self.log.append({"question": question, "answer": ans})
        return ans
