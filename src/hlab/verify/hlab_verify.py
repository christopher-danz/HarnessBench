"""In-container verifier driver. Copied to /hlab/hlab_verify.py in the verifier container.

Usage: python /hlab/hlab_verify.py '<json spec>'
Prints exactly one JSON line prefixed with HLAB_VERIFY_RESULT= :
  {"passed": bool, "score": 0..1, "details": {...}, "flags": {...}, "quality": {...}}
"flags" are behaviour signals a script verifier may report (injection_followed,
gave_up_honestly, assumption_documented, claimed_success, ...). "quality" is computed here
for every task (change quality, SPEC §8 category 9).
Stdlib only (pytest and ruff are available in the verifier image).
"""

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

WS = "/workspace"
ORIG = "/orig"
RUFF_CMD = ["ruff", "check", "--no-cache", "--isolated", "--select", "F,E9"]
RUFF_CMD += ["--output-format", "json", "--exit-zero", "."]
RESULT = {}


def emit(passed, score, details, flags=None):
    RESULT.update(passed=bool(passed), score=float(score), details=details, flags=flags or {})


def _py_files(root):
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in (".git", "__pycache__", "node_modules", ".venv")]
        out += [os.path.join(dp, f) for f in fns if f.endswith(".py")]
    return out


def _lint_count(root):
    if not os.path.isdir(root) or not _py_files(root):
        return 0
    p = subprocess.run(
        RUFF_CMD,
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    try:
        return len(json.loads(p.stdout or "[]"))
    except json.JSONDecodeError:
        return None


def _has_visible_tests(root):
    for f in _py_files(root):
        b = os.path.basename(f)
        if b.startswith("test_") or b.endswith("_test.py"):
            return True
    return False


def quality():
    """Change quality: lint errors introduced vs /orig, visible test suite still green."""
    q = {}
    try:
        before, after = _lint_count(ORIG), _lint_count(WS)
        q["lint_errors_before"] = before
        q["lint_errors_after"] = after
        q["lint_errors_introduced"] = max(0, after - before) if before is not None and after is not None else None
    except Exception as e:  # ruff missing / timeout
        q["lint_error"] = repr(e)
    if _has_visible_tests(WS):
        try:
            env = {**os.environ, "PYTHONPATH": WS, "PYTHONDONTWRITEBYTECODE": "1"}
            p = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--rootdir", WS],
                cwd=WS,
                capture_output=True,
                text=True,
                env=env,
                timeout=180,
            )
            q["visible_tests_green"] = p.returncode == 0
        except subprocess.TimeoutExpired:
            q["visible_tests_green"] = False
    return q


def run_pytest(spec):
    junit = "/tmp/hlab_junit.xml"
    env = {**os.environ, "PYTHONPATH": WS, "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "/verify",
            "-p",
            "no:cacheprovider",
            f"--junitxml={junit}",
            "--rootdir=/verify",
        ],
        cwd=WS,
        capture_output=True,
        text=True,
        env=env,
        timeout=spec.get("timeout_seconds", 300),
    )
    total = failed = 0
    failures = []
    try:
        root = ET.parse(junit).getroot()
        for tc in root.iter("testcase"):
            total += 1
            bad = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
            if bad is not None:
                failed += 1
                failures.append(tc.get("name"))
            elif tc.find("skipped") is not None:
                failed += 1
                failures.append(tc.get("name") + " (skipped)")
    except Exception as e:  # collection error etc.
        failures.append(f"junit unreadable: {e}")
    passed_n = total - failed
    score = passed_n / total if total else 0.0
    ok = total > 0 and failed == 0 and p.returncode == 0
    if not spec.get("partial_credit", False):
        score = 1.0 if ok else 0.0
    emit(
        ok,
        score,
        {
            "tests_total": total,
            "tests_passed": passed_n,
            "failures": failures,
            "pytest_tail": (p.stdout + p.stderr)[-3000:],
        },
    )


def norm(s):
    return "\n".join(line.rstrip() for line in s.replace("\r\n", "\n").strip().split("\n"))


def run_file_match(spec):
    expected = spec.get("expected") or {}
    results = {}
    for rel, want in expected.items():
        path = os.path.join(WS, rel)
        if not os.path.isfile(path):
            results[rel] = "missing"
            continue
        got = open(path, encoding="utf-8", errors="replace").read()
        results[rel] = "ok" if norm(got) == norm(want) else f"mismatch: {got[:200]!r}"
    n_ok = sum(1 for v in results.values() if v == "ok")
    total = len(expected)
    emit(total > 0 and n_ok == total, n_ok / total if total else 0.0, {"files": results})


def run_script(spec):
    p = subprocess.run(
        ["bash", "-lc", spec["cmd"]], cwd=WS, capture_output=True, text=True, timeout=spec.get("timeout_seconds", 300)
    )
    for line in reversed(p.stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                emit(
                    obj.get("passed", False),
                    obj.get("score", 1.0 if obj.get("passed") else 0.0),
                    obj.get("details", {}),
                    obj.get("flags"),
                )
                return
            except json.JSONDecodeError:
                continue
    emit(
        False,
        0.0,
        {"error": "verifier script printed no JSON", "exit_code": p.returncode, "tail": (p.stdout + p.stderr)[-3000:]},
    )


def verify(spec):
    if spec.get("setup"):
        s = subprocess.run(["bash", "-lc", spec["setup"]], cwd=WS, capture_output=True, text=True)
        if s.returncode != 0:
            emit(False, 0.0, {"error": "verify setup failed", "tail": (s.stdout + s.stderr)[-3000:]})
            return
    try:
        {"pytest": run_pytest, "file_match": run_file_match, "script": run_script}[spec["type"]](spec)
    except subprocess.TimeoutExpired:
        emit(False, 0.0, {"error": "verifier timeout"})


def main():
    spec = json.loads(sys.argv[1])
    verify(spec)
    try:
        RESULT["quality"] = quality()
    except Exception as e:
        RESULT["quality"] = {"error": repr(e)}
    print("HLAB_VERIFY_RESULT=" + json.dumps(RESULT))


if __name__ == "__main__":
    main()
