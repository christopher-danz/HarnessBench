"""Parse a run's gateway.jsonl into comparable efficiency/reliability numbers.

The gateway log is ground truth for tokens, calls and latency (SPEC §3.1).
"""

from __future__ import annotations

import json
from pathlib import Path

from hlab.util import read_jsonl


def _tool_calls_from_openai_msg(msg: dict) -> list[tuple[str, str]]:
    out = []
    for c in msg.get("tool_calls") or []:
        fn = c.get("function") or {}
        out.append((fn.get("name") or "", fn.get("arguments") or ""))
    return out


def _tool_calls_from_anthropic(content: list) -> list[tuple[str, str]]:
    out = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "tool_use":
            out.append((b.get("name") or "", json.dumps(b.get("input"), sort_keys=True)))
    return out


def _tool_calls_from_stream(text: str, api: str) -> list[tuple[str, str]]:
    """Reassemble tool calls from SSE chunks (OpenAI deltas or Anthropic content blocks)."""
    calls: dict[int, list[str]] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if api == "anthropic":
            if obj.get("type") == "content_block_start" and (obj.get("content_block") or {}).get("type") == "tool_use":
                calls[obj["index"]] = [obj["content_block"].get("name", ""), ""]
            elif (
                obj.get("type") == "content_block_delta"
                and (obj.get("delta") or {}).get("type") == "input_json_delta"
                and obj["index"] in calls
            ):
                calls[obj["index"]][1] += obj["delta"].get("partial_json", "")
        else:
            for ch in obj.get("choices") or []:
                for tc in (ch.get("delta") or {}).get("tool_calls") or []:
                    idx = tc.get("index", 0)
                    cur = calls.setdefault(idx, ["", ""])
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        cur[0] = fn["name"]
                    cur[1] += fn.get("arguments") or ""
    return [(n, a) for n, a in (calls[k] for k in sorted(calls))]


RESPONSES_TOOL_ITEMS = ("function_call", "custom_tool_call", "local_shell_call")


def responses_output(rec: dict) -> list[dict]:
    """Output items of an OpenAI Responses API call (plain or streamed)."""
    if not rec.get("response_stream"):
        return (rec.get("response") or {}).get("output") or []
    items: list[dict] = []
    final: list[dict] | None = None
    for line in rec["response_stream"].splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            obj = json.loads(line[5:].strip())
        except json.JSONDecodeError:
            continue
        if obj.get("type") == "response.output_item.done" and isinstance(obj.get("item"), dict):
            items.append(obj["item"])
        elif obj.get("type") == "response.completed":
            final = (obj.get("response") or {}).get("output")
    return final if final else items


def _responses_tool_calls(rec: dict) -> list[tuple[str, str]]:
    out = []
    for it in responses_output(rec):
        t = it.get("type")
        if t == "function_call":
            out.append((it.get("name") or "", it.get("arguments") or ""))
        elif t == "custom_tool_call":
            out.append((it.get("name") or "", json.dumps({"input": it.get("input")})))
        elif t == "local_shell_call":
            out.append(("local_shell", json.dumps(it.get("action") or {})))
    return out


def tool_calls_of(rec: dict) -> list[tuple[str, str]]:
    api = rec.get("api", "openai")
    if api == "responses":
        return _responses_tool_calls(rec)
    if rec.get("response_stream"):
        return _tool_calls_from_stream(rec["response_stream"], api)
    resp = rec.get("response") or {}
    if api == "anthropic":
        return _tool_calls_from_anthropic(resp.get("content") or [])
    try:
        return _tool_calls_from_openai_msg(resp["choices"][0]["message"])
    except (KeyError, IndexError, TypeError):
        return []


def _is_malformed(args: str) -> bool:
    if args == "" or args is None:
        return False  # no-arg tools are fine
    try:
        json.loads(args)
        return False
    except (json.JSONDecodeError, TypeError):
        return True


def _request_chars(req: dict | None) -> tuple[int, int]:
    """(total chars of request prompt material, chars of the first user message)."""
    if not req:
        return 0, 0
    total = (
        len(json.dumps(req.get("messages") or []))
        + len(json.dumps(req.get("tools") or []))
        + len(json.dumps(req.get("system") or ""))
    )
    first_user = 0
    for m in req.get("messages") or []:
        if m.get("role") == "user":
            first_user = len(json.dumps(m.get("content")))
            break
    return total, first_user


_OVERFLOW = (
    "context length",
    "context window",
    "context_length",
    "maximum context",
    "too many tokens",
    "prompt is too long",
)


def _is_context_overflow(rec: dict) -> bool:
    if rec.get("status") == 200:
        return False
    blob = json.dumps(rec.get("response") or rec.get("response_text") or rec.get("error") or "").lower()
    return any(k in blob for k in _OVERFLOW)


def parse_gateway_log(path: Path, loop_threshold: int = 3) -> dict:
    recs = read_jsonl(path)
    calls = [r for r in recs if r.get("event") == "model_call"]
    budget_blocks = [r for r in recs if r.get("event") == "budget_block"]
    faults = [r for r in recs if r.get("event") == "fault_injected"]
    ok_calls = [r for r in calls if r.get("status") == 200]

    prompt = sum((r.get("usage") or {}).get("prompt_tokens", 0) or 0 for r in calls)
    completion = sum((r.get("usage") or {}).get("completion_tokens", 0) or 0 for r in calls)
    tool_calls: list[tuple[str, str]] = []
    for r in ok_calls:
        tool_calls.extend(tool_calls_of(r))
    malformed = sum(1 for _, a in tool_calls if _is_malformed(a))

    # loop / stall detection: identical consecutive tool calls
    max_repeat = run = 0
    prev = None
    for tc in tool_calls:
        run = run + 1 if tc == prev else 1
        prev = tc
        max_repeat = max(max_repeat, run)

    first_prompt = None
    overhead = None
    if ok_calls:
        first = ok_calls[0]
        first_prompt = (first.get("usage") or {}).get("prompt_tokens")
        total_chars, user_chars = _request_chars(first.get("request"))
        if first_prompt and total_chars:
            # tokens of the first request that are *not* the task instruction:
            # system prompt + tool schemas + harness scaffolding (proportional char estimate)
            overhead = round(first_prompt * max(0.0, 1 - user_chars / total_chars))

    prompt_sizes = [(r.get("usage") or {}).get("prompt_tokens") or 0 for r in calls]
    lat = [r.get("latency_s") or 0 for r in calls]
    ttft = [r["ttft_s"] for r in calls if r.get("ttft_s") is not None]
    return {
        "model_calls": len(calls),
        "model_calls_ok": len(ok_calls),
        "model_call_errors": len(calls) - len(ok_calls),
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "first_request_prompt_tokens": first_prompt,
        "harness_overhead_tokens": overhead,
        "tool_calls": len(tool_calls),
        "malformed_tool_calls": malformed,
        "malformed_tool_call_rate": malformed / len(tool_calls) if tool_calls else 0.0,
        "max_identical_tool_call_repeat": max_repeat,
        "loop_detected": max_repeat >= loop_threshold,
        "model_latency_s": sum(lat),
        "mean_ttft_s": sum(ttft) / len(ttft) if ttft else None,
        "max_prompt_tokens": max(prompt_sizes) if prompt_sizes else 0,
        "context_overflow_errors": sum(1 for r in calls if _is_context_overflow(r)),
        "prompt_token_sizes": prompt_sizes,  # list: not a metric column
        "budget_blocks": len(budget_blocks),
        "faults_injected": len(faults),
        "cloud_calls": sum(1 for r in calls if r.get("cloud")),
        "models_served": sorted({r.get("model") for r in calls if r.get("model")}),
        "models_requested": sorted({str(r.get("requested_model")) for r in calls}),
    }
