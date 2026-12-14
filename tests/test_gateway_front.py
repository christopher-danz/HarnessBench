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
