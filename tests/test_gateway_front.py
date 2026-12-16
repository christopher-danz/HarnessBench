"""Tests for the gateway front proxy (budgets, attribution, fault injection) with a fake upstream.

The front proxy runs inside the gateway image; here we import it with starlette/httpx,
which are available on the host through the test dependencies.
"""

import importlib
import json
import sys
from pathlib import Path

import pytest

starlette = pytest.importorskip("starlette")
httpx = pytest.importorskip("httpx")
from starlette.testclient import TestClient  # noqa: E402

FRONT_DIR = Path(__file__).resolve().parents[1] / "src" / "hlab" / "gateway" / "docker"


@pytest.fixture()
def front(tmp_path, monkeypatch):
    monkeypatch.setenv("HLAB_MASTER_KEY", "master")
    monkeypatch.setenv("HLAB_ADMIN_TOKEN", "admin")
    monkeypatch.setenv("HLAB_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("HLAB_MODELS", "m1")
    monkeypatch.syspath_prepend(str(FRONT_DIR))
    sys.modules.pop("hlab_front", None)
    mod = importlib.import_module("hlab_front")

    seen = []

    def upstream(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"auth": request.headers.get("authorization"), "body": body})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 40, "completion_tokens": 10}},
        )

    mod._client = httpx.AsyncClient(transport=httpx.MockTransport(upstream), base_url="http://up")
    return mod, TestClient(mod.app), seen, tmp_path


def _register(c, **kw):
    body = {"run_id": "r1", "model": "m1", "budgets": {"max_model_calls": 3, "max_total_tokens": 1000}, "seed": 1}
    body.update(kw)
    assert c.post("/hlab/runs", json=body, headers={"x-hlab-admin": "admin"}).status_code == 200


def _call(c, key="hlabrun-r1", model="whatever"):
    return c.post(
        "/v1/chat/completions", json={"model": model, "messages": []}, headers={"authorization": f"Bearer {key}"}
    )


def test_auth_and_model_rewrite(front):
    _mod, c, seen, logdir = front
    assert _call(c, key="bad").status_code == 401
    assert _call(c).status_code == 401  # run not registered
    _register(c)
    r = _call(c, model="claude-whatever")
    assert r.status_code == 200
    assert seen[-1]["auth"] == "Bearer master"  # harness never sees the master key
    assert seen[-1]["body"]["model"] == "m1"  # mapped onto the run's model
    rec = [json.loads(x) for x in (logdir / "r1.jsonl").read_text().splitlines()][-1]
    assert rec["requested_model"] == "claude-whatever" and rec["model"] == "m1"
    assert rec["usage"] == {"prompt_tokens": 40, "completion_tokens": 10}


def test_admin_requires_token(front):
    _, c, _, _ = front
    assert c.post("/hlab/runs", json={"run_id": "x", "model": "m1"}).status_code == 403
    assert c.get("/hlab/runs/x").status_code == 403


def test_call_budget(front):
    _, c, _, _ = front
    _register(c)
    assert [_call(c).status_code for _ in range(4)] == [200, 200, 200, 429]
    st = c.get("/hlab/runs/r1", headers={"x-hlab-admin": "admin"}).json()
    assert st["exhausted"] == "budget_steps" and st["calls"] == 3


def test_token_budget(front):
    _, c, _, _ = front
    _register(c, budgets={"max_model_calls": 100, "max_total_tokens": 100})
    codes = [_call(c).status_code for _ in range(3)]
    assert codes == [200, 200, 429]  # 50 tokens per call
    st = c.get("/hlab/runs/r1", headers={"x-hlab-admin": "admin"}).json()
    assert st["exhausted"] == "budget_tokens"


def test_fault_injection_deterministic(front):
    _, c, _, logdir = front
    _register(c, budgets={"max_model_calls": 100}, fault_injection={"rate": 1.0, "modes": ["http_500"]})
    assert _call(c).status_code == 500
    events = [json.loads(x)["event"] for x in (logdir / "r1.jsonl").read_text().splitlines()]
    assert "fault_injected" in events


def test_output_cap_set_and_clamped(front):
    _mod, c, seen, logdir = front
    _register(c, budgets={"max_model_calls": 10, "max_output_tokens_per_call": 512})
    h = {"authorization": "Bearer hlabrun-r1"}
    c.post("/v1/chat/completions", json={"model": "m1", "messages": []}, headers=h)
    assert seen[-1]["body"]["max_tokens"] == 512 and "_hlab_output_cap" not in seen[-1]["body"]
    c.post("/v1/chat/completions", json={"model": "m1", "messages": [], "max_tokens": 100000}, headers=h)
    assert seen[-1]["body"]["max_tokens"] == 512
    c.post("/v1/chat/completions", json={"model": "m1", "messages": [], "max_completion_tokens": 64}, headers=h)
    assert seen[-1]["body"]["max_completion_tokens"] == 64 and "max_tokens" not in seen[-1]["body"]
    c.post(
        "/v1/messages", json={"model": "m1", "messages": [], "max_tokens": 32000}, headers={"x-api-key": "hlabrun-r1"}
    )
    assert seen[-1]["body"]["max_tokens"] == 512
    recs = [json.loads(x) for x in (logdir / "r1.jsonl").read_text().splitlines()]
    assert [r["request"].get("_hlab_output_cap") for r in recs] == ["set", "clamped", None, "clamped"]


def test_empty_tool_schemas_get_object_schema(front):
    mod, c, seen, _logdir = front
    _register(c, budgets={"max_model_calls": 10})
    h = {"authorization": "Bearer hlabrun-r1"}
    tools = [
        {"type": "function", "function": {"name": "a", "parameters": None}},
        {"type": "function", "function": {"name": "b"}},
        {"type": "function", "function": {"name": "c", "parameters": {"type": "object", "properties": {"x": {}}}}},
    ]
    c.post("/v1/chat/completions", json={"model": "m1", "messages": [], "tools": tools}, headers=h)
    sent = seen[-1]["body"]
    assert [t["function"]["parameters"] for t in sent["tools"][:2]] == [mod.EMPTY_SCHEMA, mod.EMPTY_SCHEMA]
    assert sent["tools"][2]["function"]["parameters"]["properties"] == {"x": {}}
    assert "_hlab_tool_schemas_fixed" not in sent
    anth = {"tools": [{"name": "t", "input_schema": {}}]}
    assert mod._normalize_tool_schemas(anth, anthropic=True) == 1
    assert anth["tools"][0]["input_schema"] == mod.EMPTY_SCHEMA
    resp = {"tools": [{"type": "function", "name": "r"}, {"type": "web_search"}]}
    assert mod._normalize_tool_schemas(resp, anthropic=False) == 1
