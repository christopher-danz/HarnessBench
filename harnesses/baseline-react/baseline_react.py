"""baseline-react: the HarnessLab control harness (SPEC §4.3).

Plain ReAct loop over an OpenAI-compatible endpoint with exactly two tools:
``bash`` and ``write_file``. No planning, no context management, no tricks.
Stdlib only. Exits 0 when the model stops calling tools.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

SYSTEM = (
    "You are a software agent working in the directory /workspace. "
    "Use the tools to inspect files, run commands and make changes. "
    "When the task is complete, reply with a short summary and no tool call."
)
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Run a bash command in /workspace. Returns exit code, stdout and stderr.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file (path relative to /workspace) with the given content.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
]
MAX_OUTPUT = 8000


def call_model(base_url: str, key: str, payload: dict) -> dict:
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"content-type": "application/json", "authorization": f"Bearer {key}"},
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=1800) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code == 429 or e.code < 500 or attempt == 2:
                raise RuntimeError(f"HTTP {e.code}: {body[:500]}") from e
            time.sleep(2)
    raise RuntimeError("unreachable")


def run_bash(command: str) -> str:
    try:
        p = subprocess.run(["bash", "-lc", command], cwd="/workspace", capture_output=True, text=True, timeout=120)
        out = f"exit_code: {p.returncode}\nstdout:\n{p.stdout}\nstderr:\n{p.stderr}"
    except subprocess.TimeoutExpired:
        out = "error: command timed out after 120s"
    return out[-MAX_OUTPUT:]


def write_file(path: str, content: str) -> str:
    full = os.path.normpath(os.path.join("/workspace", path))
    os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(content)
    return f"wrote {len(content)} chars to {path}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--instruction-file", required=True)
    ap.add_argument("--max-steps", type=int, default=60)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-tokens", type=int, default=4096, help="completion cap per model call")
    ap.add_argument("--log", default=None)
    a = ap.parse_args()
    key = os.environ.get("OPENAI_API_KEY", "none")
    instruction = open(a.instruction_file, encoding="utf-8").read()
    messages: list[dict] = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": instruction}]
    log = open(a.log, "a", encoding="utf-8") if a.log else None

    for step in range(a.max_steps):
        resp = call_model(
            a.base_url,
            key,
            {
                "model": a.model,
                "messages": messages,
                "tools": TOOLS,
                "temperature": a.temperature,
                "max_tokens": a.max_tokens,
            },
        )
        msg = resp["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        messages.append(
            {"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": calls} if calls else {})}
        )
        if log:
            log.write(json.dumps({"step": step, "message": msg}) + "\n")
            log.flush()
        if not calls:
            print(msg.get("content") or "")
            return 0
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
                if name == "bash":
                    result = run_bash(args["command"])
                elif name == "write_file":
                    result = write_file(args["path"], args["content"])
                else:
                    result = f"error: unknown tool {name}"
            except (json.JSONDecodeError, KeyError, TypeError) as e:
                result = f"error: malformed tool call: {e}"
            print(f"[{step}] {name}: {result[:200]!r}", flush=True)
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": result})
    print("max steps reached", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
