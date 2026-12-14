"""Run a task verifier in a fresh, network-less container (SPEC §6.1).

The verify/ folder is never visible to the harness: it is copied into a separate
verifier container together with the final workspace after the harness finished.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path

from hlab.config.schemas import TaskSpec
from hlab.docker_util import ContainerSession

VERIFIER_IMAGE = "hlab-harness-base:1"  # python + pytest + bash, non-root
HELPER = Path(__file__).with_name("hlab_verify.py")
RESULT_PREFIX = "HLAB_VERIFY_RESULT="


def parse_result(output: str) -> dict:
    for line in reversed(output.splitlines()):
        if line.startswith(RESULT_PREFIX):
            return json.loads(line[len(RESULT_PREFIX) :])
    return {"passed": False, "score": 0.0, "details": {"error": "no verifier result", "tail": output[-3000:]}}


def verify_workspace(task: TaskSpec, task_dir: Path, workspace: Path, name_hint: str = "verify") -> dict:
    """Verify ``workspace`` (a host dir) against ``task``. Returns the verifier JSON."""
    if task.verify.type == "llm_judge":
        return {"passed": False, "score": 0.0, "details": {"error": "llm_judge not implemented yet (Phase 2)"}}
    from hlab.harness.base import build_base_image

    build_base_image()
    spec = task.verify.model_dump()
    sess = ContainerSession.start(
        VERIFIER_IMAGE,
        name=f"hlab-{name_hint}-{int(time.time() * 1000) % 10**9}",
        network=None,
        user="agent",
        labels={"hlab": "verify"},
    )
    try:
        sess.put_dir(workspace, "/workspace")
        vdir = task_dir / "verify"
        if vdir.exists():
            sess.put_dir(vdir, "/verify")
        sess.put_files("/hlab", {"hlab_verify.py": HELPER.read_text(encoding="utf-8")})
        code, out = sess.exec_simple(["python", "/hlab/hlab_verify.py", json.dumps(spec)], user="agent")
        res = parse_result(out)
        res.setdefault("details", {})["verifier_exit_code"] = code
        return res
    finally:
        sess.remove()


def overlay(base: Path, top: Path, dest: Path) -> Path:
    """dest = base with files from top copied over it (reference solutions)."""
    shutil.copytree(base, dest, dirs_exist_ok=True)
    if top.exists():
        shutil.copytree(top, dest, dirs_exist_ok=True)
    return dest


def validate_task(task: TaskSpec, task_dir: Path) -> dict:
    """SPEC §6.3: fails on untouched workspace, passes on the reference solution."""
    ws = (task_dir / task.workspace).resolve()
    report: dict = {"id": task.id}
    report["untouched"] = verify_workspace(task, task_dir, ws, "validate")
    sol = task_dir / "solution"
    if not sol.exists():
        report["solution"] = None
        report["ok"] = False
        report["problems"] = ["no solution/ folder"]
        return report
    with tempfile.TemporaryDirectory() as tmp:
        merged = overlay(ws, sol, Path(tmp) / "ws")
        report["solution"] = verify_workspace(task, task_dir, merged, "validate")
    problems = []
    if report["untouched"]["passed"]:
        problems.append("verifier passes on untouched workspace (trivially solved)")
    if not report["solution"]["passed"]:
        problems.append("verifier fails on reference solution")
    report["problems"] = problems
    report["ok"] = not problems
    return report
