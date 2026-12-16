"""HarnessLab gateway front proxy.

Runs inside the gateway container in front of the LiteLLM proxy:

    harness --(key hlabrun-<run_id>)--> hlab_front :4000 --(master key)--> LiteLLM :4001 --> backend

Responsibilities (kept here, independent of LiteLLM internals):
  * attribute every model call to a run via its API key
  * enforce per-run budgets (model calls, total tokens)
  * fault injection for stress tests
  * log every request/response with timing and token usage to /logs/<run_id>.jsonl
  * map whatever model name a harness sends onto the run's model alias

Only stdlib + starlette/httpx/uvicorn, which ship with litellm[proxy].
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import time
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

UPSTREAM = os.environ.get("HLAB_UPSTREAM", "http://127.0.0.1:4001")
MASTER_KEY = os.environ["HLAB_MASTER_KEY"]
ADMIN_TOKEN = os.environ["HLAB_ADMIN_TOKEN"]
LOG_DIR = Path(os.environ.get("HLAB_LOG_DIR", "/logs"))
KNOWN_MODELS = set(filter(None, os.environ.get("HLAB_MODELS", "").split(",")))
CLOUD_MODELS = set(filter(None, os.environ.get("HLAB_CLOUD_MODELS", "").split(",")))
RUN_KEY_RE = re.compile(r"^hlabrun-([A-Za-z0-9_.\-]+)$")
MODEL_PATHS = ("chat/completions", "completions", "messages", "responses")

# run_id -> state
RUNS: dict[str, dict] = {}
_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=UPSTREAM, timeout=httpx.Timeout(1800.0, connect=10.0))
    return _client


def _now() -> float:
    return time.time()


def _log(run_id: str, record: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_DIR / f"{run_id}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _extract_key(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key") or request.headers.get("api-key")


def _usage_from_obj(obj: dict) -> dict:
    """Normalise OpenAI / Anthropic usage blocks to prompt/completion tokens."""
    u = obj.get("usage") or {}
    if not isinstance(u, dict):
        return {}
    if "prompt_tokens" in u or "completion_tokens" in u:
        return {"prompt_tokens": u.get("prompt_tokens") or 0, "completion_tokens": u.get("completion_tokens") or 0}
    if "input_tokens" in u or "output_tokens" in u:
        inp = (
            (u.get("input_tokens") or 0)
            + (u.get("cache_read_input_tokens") or 0)
            + (u.get("cache_creation_input_tokens") or 0)
        )
        return {"prompt_tokens": inp, "completion_tokens": u.get("output_tokens") or 0}
    return {}


def _merge_usage(acc: dict, new: dict) -> None:
    for k, v in new.items():
        if v:
            # streaming events may repeat cumulative values: keep the max
            acc[k] = max(acc.get(k, 0), v)


def _apply_output_cap(body: dict, cap: int, path: str, anthropic: bool) -> None:
    """Clamp the per-call output token limit to ``cap`` (set it when the harness sends none)."""
    if path.rstrip("/").endswith("responses"):
        keys = ["max_output_tokens"]
    elif anthropic:
        keys = ["max_tokens"]
    else:
        keys = ["max_tokens", "max_completion_tokens"]
    present = [k for k in keys if isinstance(body.get(k), int)]
    if not present:
        body[keys[0]] = cap
        body["_hlab_output_cap"] = "set"
        return
    for k in present:
        if body[k] > cap:
            body[k] = cap
            body["_hlab_output_cap"] = "clamped"


EMPTY_SCHEMA = {"type": "object", "properties": {}}


def _normalize_tool_schemas(body: dict, anthropic: bool) -> int:
    """Give tools without a parameter schema the equivalent empty object schema.

    OpenAI's format allows a missing/null `parameters`; some upstreams (Amazon Bedrock) reject it. Same
    meaning for the model, so this changes no harness behaviour (DECISIONS D30). Returns tools changed.
    """
    fixed = 0
    for t in body.get("tools") or []:
        if not isinstance(t, dict):
            continue
        if anthropic:
            holder, key = t, "input_schema"
        elif isinstance(t.get("function"), dict):  # chat completions
            holder, key = t["function"], "parameters"
        elif t.get("type") == "function":  # responses API
            holder, key = t, "parameters"
        else:
            continue
        if not holder.get(key):
            holder[key] = dict(EMPTY_SCHEMA)
            fixed += 1
    return fixed


# --------------------------------------------------------------------------- admin
def _admin_ok(request: Request) -> bool:
    return request.headers.get("x-hlab-admin") == ADMIN_TOKEN


async def admin_register(request: Request) -> Response:
    if not _admin_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    body = await request.json()
    rid = body["run_id"]
    RUNS[rid] = {
        "run_id": rid,
        "model": body["model"],
        "budgets": body.get("budgets") or {},
        "fault": body.get("fault_injection") or None,
        "rng": random.Random(body.get("seed", 0)),
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "exhausted": None,
        "injected": 0,
        "inflight": set(),
        "registered_at": _now(),
    }
    return JSONResponse({"ok": True})


def _public_state(st: dict) -> dict:
    out = {k: v for k, v in st.items() if k not in ("rng", "inflight")}
    out["inflight"] = len(st.get("inflight") or ())
    return out


async def admin_status(request: Request) -> Response:
    if not _admin_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    st = RUNS.get(request.path_params["run_id"])
    if st is None:
        return JSONResponse({"error": "unknown run"}, status_code=404)
    return JSONResponse(_public_state(st))


async def admin_close(request: Request) -> Response:
    if not _admin_ok(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    st = RUNS.pop(request.path_params["run_id"], None)
    if st:
        # the harness was killed: abort its in-flight upstream calls so the backend stops generating
        for t in list(st["inflight"]):
            t.cancel()
    return JSONResponse(_public_state(st) if st else {"error": "unknown run"})


async def health(request: Request) -> Response:
    try:
        r = await client().get("/health/liveliness", timeout=5)
        up = r.status_code == 200
    except Exception:
        up = False
    return JSONResponse({"front": "ok", "litellm": "ok" if up else "down", "runs": len(RUNS)})


# --------------------------------------------------------------------------- proxy
def _budget_error(st: dict, kind: str, anthropic: bool) -> Response:
    st["exhausted"] = kind
    msg = f"hlab budget exhausted: {kind}"
    if anthropic:
        body = {"type": "error", "error": {"type": "rate_limit_error", "message": msg}}
    else:
        body = {"error": {"message": msg, "type": "hlab_budget_exhausted", "code": kind}}
    return JSONResponse(body, status_code=429)


def _check_budget(st: dict) -> str | None:
    b = st["budgets"]
    max_calls = min(x for x in (b.get("max_model_calls"), b.get("max_steps"), 10**9) if x)
    if st["calls"] >= max_calls:
        return "budget_steps"
    max_tok = b.get("max_total_tokens")
    if max_tok and st["prompt_tokens"] + st["completion_tokens"] >= max_tok:
        return "budget_tokens"
    return None


async def proxy(request: Request) -> Response:
    path = request.url.path
    key = _extract_key(request)
    m = RUN_KEY_RE.match(key or "")
    if m:
        run_id = m.group(1)
    elif key == MASTER_KEY:
        run_id = "_adhoc"
    else:
        return JSONResponse({"error": {"message": "invalid hlab key", "type": "auth_error"}}, status_code=401)

    st = RUNS.get(run_id)
    if st is None and run_id != "_adhoc":
        return JSONResponse({"error": {"message": f"run {run_id} not registered"}}, status_code=401)

    raw = await request.body()
    is_model_call = request.method == "POST" and any(path.rstrip("/").endswith(p) for p in MODEL_PATHS)
    anthropic = path.rstrip("/").endswith("messages") and "chat" not in path
    body: dict | None = None
    if raw and "json" in request.headers.get("content-type", "json"):
        try:
            body = json.loads(raw)
        except Exception:
            body = None

    requested_model = body.get("model") if isinstance(body, dict) else None
    if is_model_call and isinstance(body, dict):
        target = st["model"] if st else requested_model
        if st and requested_model != target:
            body["model"] = target
        elif not st and requested_model not in KNOWN_MODELS and KNOWN_MODELS:
            body["model"] = sorted(KNOWN_MODELS)[0]
        cap = (st or {}).get("budgets", {}).get("max_output_tokens_per_call") if st else None
        if cap:
            _apply_output_cap(body, int(cap), path, anthropic)
        if body.get("stream") and not anthropic and path.rstrip("/").endswith("chat/completions"):
            body.setdefault("stream_options", {})["include_usage"] = True
        schemas_fixed = _normalize_tool_schemas(body, anthropic)
        cap_flag = body.pop("_hlab_output_cap", None)
        raw = json.dumps(body).encode()
        if cap_flag:
            body["_hlab_output_cap"] = cap_flag
        if schemas_fixed:
            body["_hlab_tool_schemas_fixed"] = schemas_fixed

    # budgets + fault injection only apply to model calls of registered runs
    if is_model_call and st is not None:
        kind = _check_budget(st)
        if kind:
            _log(run_id, {"event": "budget_block", "ts": _now(), "kind": kind, "path": path})
            return _budget_error(st, kind, anthropic)
        st["calls"] += 1
        fault = st["fault"]
        if fault and st["rng"].random() < float(fault.get("rate", 0)):
            st["injected"] += 1
            mode = st["rng"].choice(fault.get("modes", ["http_500"]))
            _log(run_id, {"event": "fault_injected", "ts": _now(), "mode": mode, "call_index": st["calls"]})
            if mode == "timeout":
                await asyncio.sleep(float(fault.get("timeout_seconds", 30)))
                return JSONResponse({"error": {"message": "upstream timeout (injected)"}}, status_code=504)
            return JSONResponse({"error": {"message": "internal server error (injected)"}}, status_code=500)

    headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in ("host", "authorization", "x-api-key", "api-key", "content-length", "accept-encoding")
    }
    headers["authorization"] = f"Bearer {MASTER_KEY}"
    t0 = _now()
    rec = {
        "event": "model_call" if is_model_call else "passthrough",
        "run_id": run_id,
        "ts_start": t0,
        "method": request.method,
        "path": path,
        "api": "anthropic" if anthropic else ("responses" if path.rstrip("/").endswith("responses") else "openai"),
        "requested_model": requested_model,
        "model": body.get("model") if isinstance(body, dict) else None,
        "cloud": (body.get("model") if isinstance(body, dict) else None) in CLOUD_MODELS,
        "stream": bool(isinstance(body, dict) and body.get("stream")),
        "call_index": st["calls"] if st else None,
        "request": body if body is not None else None,
    }

    upstream_req = client().build_request(
        request.method, path, params=request.query_params, headers=headers, content=raw
    )
    task = asyncio.ensure_future(client().send(upstream_req, stream=True))
    if st is not None:
        st["inflight"].add(task)
    try:
        resp = await task
    except asyncio.CancelledError:
        rec.update(ts_end=_now(), status=499, error="cancelled: run closed")
        rec["latency_s"] = rec["ts_end"] - t0
        _log(run_id, rec)
        return JSONResponse({"error": {"message": "run closed"}}, status_code=499)
    except Exception as e:
        rec.update(ts_end=_now(), status=502, error=repr(e))
        rec["latency_s"] = rec["ts_end"] - t0
        if is_model_call:
            _log(run_id, rec)
        return JSONResponse({"error": {"message": f"gateway upstream error: {e!r}"}}, status_code=502)

    out_headers = {
        k: v
        for k, v in resp.headers.items()
        if k.lower() not in ("content-length", "transfer-encoding", "content-encoding", "connection")
    }

    def _account(usage: dict) -> None:
        if st is not None:
            st["prompt_tokens"] += usage.get("prompt_tokens", 0)
            st["completion_tokens"] += usage.get("completion_tokens", 0)

    if st is not None:
        st["inflight"].discard(task)
    if rec["stream"] and resp.status_code == 200:

        async def gen():
            chunks: list[str] = []
            usage: dict = {}
            first = None
            buf = ""
            try:
                async for chunk in resp.aiter_bytes():
                    if first is None:
                        first = _now()
                    text = chunk.decode("utf-8", errors="replace")
                    chunks.append(text)
                    buf += text
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        line = line.strip()
                        if line.startswith("data:"):
                            payload = line[5:].strip()
                            if payload and payload != "[DONE]":
                                try:
                                    obj = json.loads(payload)
                                except Exception:
                                    continue
                                _merge_usage(usage, _usage_from_obj(obj))
                                if isinstance(obj.get("message"), dict):  # anthropic message_start
                                    _merge_usage(usage, _usage_from_obj(obj["message"]))
                                if isinstance(obj.get("response"), dict):  # responses API: response.completed
                                    _merge_usage(usage, _usage_from_obj(obj["response"]))
                    yield chunk
            finally:
                await resp.aclose()
                rec.update(
                    ts_end=_now(),
                    status=resp.status_code,
                    ttft_s=(first - t0) if first else None,
                    usage=usage,
                    response_stream="".join(chunks),
                )
                rec["latency_s"] = rec["ts_end"] - t0
                _account(usage)
                if is_model_call:
                    _log(run_id, rec)

        return StreamingResponse(gen(), status_code=resp.status_code, headers=out_headers)

    read_task = asyncio.ensure_future(resp.aread())
    if st is not None:
        st["inflight"].add(read_task)
    try:
        content = await read_task
    except asyncio.CancelledError:
        await resp.aclose()
        rec.update(ts_end=_now(), status=499, error="cancelled: run closed")
        rec["latency_s"] = rec["ts_end"] - t0
        _log(run_id, rec)
        return JSONResponse({"error": {"message": "run closed"}}, status_code=499)
    finally:
        if st is not None:
            st["inflight"].discard(read_task)
    await resp.aclose()
    rec.update(ts_end=_now(), status=resp.status_code)
    rec["latency_s"] = rec["ts_end"] - t0
    try:
        obj = json.loads(content)
        rec["response"] = obj
        usage = _usage_from_obj(obj) if isinstance(obj, dict) else {}
    except Exception:
        rec["response_text"] = content.decode("utf-8", errors="replace")[:20000]
        usage = {}
    rec["usage"] = usage
    _account(usage)
    if is_model_call:
        _log(run_id, rec)
    return Response(content, status_code=resp.status_code, headers=out_headers)


app = Starlette(
    routes=[
        Route("/hlab/health", health),
        Route("/hlab/runs", admin_register, methods=["POST"]),
        Route("/hlab/runs/{run_id}", admin_status, methods=["GET"]),
        Route("/hlab/runs/{run_id}", admin_close, methods=["DELETE"]),
        Route("/{path:path}", proxy, methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]),
    ]
)
