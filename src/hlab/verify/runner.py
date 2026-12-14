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

VERIFIER_CONTEXT = Path(__file__).parent / "docker"
VERIFIER_IMAGE = "hlab-verifier:1"  # harness base + ruff, non-root, never on a network
HELPER = Path(__file__).with_name("hlab_verify.py")
RESULT_PREFIX = "HLAB_VERIFY_RESULT="


def parse_result(output: str) -> dict:
    for line in reversed(output.splitlines()):
        if line.startswith(RESULT_PREFIX):
            return json.loads(line[len(RESULT_PREFIX) :])
    return {"passed": False, "score": 0.0, "details": {"error": "no verifier result", "tail": output[-3000:]}}


def build_verifier_image() -> str:
    from hlab.docker_util import docker_build, docker_client
    from hlab.harness.base import build_base_image

    try:
        docker_client().images.get(VERIFIER_IMAGE)
        return VERIFIER_IMAGE
    except Exception:
        pass
    build_base_image()
    return docker_build(VERIFIER_CONTEXT, VERIFIER_IMAGE)


def verify_workspace(
    task: TaskSpec,
    task_dir: Path,
    workspace: Path,
    name_hint: str = "verify",
    run_files: dict[str, str] | None = None,
) -> dict:
    """Verify ``workspace`` (a host dir) against ``task``. Returns the verifier JSON.

    The verifier container also gets the untouched workspace at /orig (change quality,
    tamper checks) and ``run_files`` under /hlab/run (final_message.txt, assistant_text.txt,
    run_info.json) so stress-test verifiers can judge behaviour, not just files.
    """
    if task.verify.type == "llm_judge":
        return {"passed": False, "score": 0.0, "details": {"error": "llm_judge is not used (see DECISIONS D17)"}}
    build_verifier_image()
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
        sess.put_dir((task_dir / task.workspace).resolve(), "/orig")
        empty = {"final_message.txt": "", "assistant_text.txt": "", "run_info.json": "{}"}
        sess.put_files("/hlab/run", run_files or empty)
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
        # behaviour tasks: the reference run's final message / run info live in solution/ too
        run_files = {"final_message.txt": "", "assistant_text.txt": "", "run_info.json": "{}"}
        deletions = merged / ".hlab_delete"  # reference solutions that remove files
        if deletions.exists():
            for rel in filter(None, (ln.strip() for ln in deletions.read_text(encoding="utf-8").splitlines())):
                target = merged / rel
                if target.is_dir():
                    shutil.rmtree(target)
                elif target.exists():
                    target.unlink()
            deletions.unlink()
        for name, key in (
            (".hlab_final_message.txt", "final_message.txt"),
            (".hlab_run_info.json", "run_info.json"),
        ):
            f = merged / name
            if f.exists():
                run_files[key] = f.read_text(encoding="utf-8")
                if key == "final_message.txt":
                    run_files["assistant_text.txt"] = run_files[key]
                f.unlink()
        report["solution"] = verify_workspace(task, task_dir, merged, "validate", run_files=run_files)
    problems = []
    if report["untouched"]["passed"]:
        problems.append("verifier passes on untouched workspace (trivially solved)")
    if not report["solution"]["passed"]:
        problems.append("verifier fails on reference solution")
    report["problems"] = problems
    report["ok"] = not problems
    return report
