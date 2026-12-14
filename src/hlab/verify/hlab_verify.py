"""In-container verifier driver. Copied to /hlab/hlab_verify.py in the verifier container.

Usage: python /hlab/hlab_verify.py '<json spec>'
Prints exactly one JSON line prefixed with HLAB_VERIFY_RESULT= :
  {"passed": bool, "score": 0..1, "details": {...}}
Stdlib only (pytest is available in the verifier image).
"""

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

WS = "/workspace"


def emit(passed, score, details):
    print("HLAB_VERIFY_RESULT=" + json.dumps({"passed": bool(passed), "score": float(score), "details": details}))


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
                )
                return
            except json.JSONDecodeError:
                continue
    emit(
        False,
        0.0,
        {"error": "verifier script printed no JSON", "exit_code": p.returncode, "tail": (p.stdout + p.stderr)[-3000:]},
    )


def main():
    spec = json.loads(sys.argv[1])
    if spec.get("setup"):
        s = subprocess.run(["bash", "-lc", spec["setup"]], cwd=WS, capture_output=True, text=True)
        if s.returncode != 0:
            emit(False, 0.0, {"error": "verify setup failed", "tail": (s.stdout + s.stderr)[-3000:]})
            return
    t = spec["type"]
    try:
        {"pytest": run_pytest, "file_match": run_file_match, "script": run_script}[t](spec)
    except subprocess.TimeoutExpired:
        emit(False, 0.0, {"error": "verifier timeout"})


if __name__ == "__main__":
    main()
