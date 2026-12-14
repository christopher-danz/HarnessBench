"""Model backends: identity (for manifests), serve/stop, probe (SPEC §5)."""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

from hlab.config.loader import state_dir
from hlab.config.schemas import ModelSpec

OLLAMA_HOST = os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")
LLAMACPP_PORT = int(os.environ.get("HLAB_LLAMACPP_PORT", "8080"))


def _post(url: str, body: dict, timeout: float = 600) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def _get(url: str, timeout: float = 10) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


# --------------------------------------------------------------------------- identity
def model_identity(spec: ModelSpec) -> dict:
    """Everything that defines the model for reproducibility."""
    ident = {
        "alias": spec.alias,
        "backend": spec.backend,
        "context": spec.context,
        "quant": spec.quant,
        "params_b": spec.params_b,
        "family": spec.family,
    }
    if spec.backend == "ollama":
        ident["ollama_model"] = spec.ollama_model
        try:
            show = _post(f"{OLLAMA_HOST}/api/show", {"model": spec.ollama_model}, timeout=10)
            det = show.get("details", {})
            ident["quant"] = det.get("quantization_level") or spec.quant
            ident["parameter_size"] = det.get("parameter_size")
            ident["format"] = det.get("format")
            ident["modelfile_params"] = show.get("parameters")
            tags = _get(f"{OLLAMA_HOST}/api/tags")
            for m in tags.get("models", []):
                if m["name"] in (spec.ollama_model, f"{spec.ollama_model}:latest"):
                    ident["digest"] = m.get("digest")
            ident["backend_version"] = _get(f"{OLLAMA_HOST}/api/version").get("version")
        except Exception as e:
            ident["error"] = repr(e)
    elif spec.backend == "llamacpp":
        ident.update(file=spec.file, sha256=spec.sha256, llamacpp_args=spec.llamacpp_args)
        ident["backend_version"] = llamacpp_version()
    elif spec.backend == "cloud":
        ident.update(provider=spec.provider, model_id=spec.model_id)
    return ident


def llamacpp_bin() -> str:
    return os.environ.get("HLAB_LLAMA_SERVER", "llama-server")


def llamacpp_version() -> str | None:
    try:
        out = subprocess.run([llamacpp_bin(), "--version"], capture_output=True, text=True, timeout=10)
        return (out.stdout + out.stderr).strip().splitlines()[0]
    except Exception:
        return None


def models_dir() -> Path:
    return Path(os.environ.get("HLAB_MODELS_DIR", state_dir() / "models"))


# --------------------------------------------------------------------------- serve / stop
def serve(spec: ModelSpec) -> None:
    """Make the model's backend ready and load the model."""
    if spec.backend == "ollama":
        # load into VRAM and keep it there during the block
        _post(f"{OLLAMA_HOST}/api/generate", {"model": spec.ollama_model, "prompt": "", "keep_alive": "60m"})
    elif spec.backend == "llamacpp":
        stop_llamacpp()
        path = models_dir() / (spec.file or "")
        if not path.exists():
            raise FileNotFoundError(f"{path} missing; run `hlab models pull {spec.alias}`")
        log = open(state_dir() / "llama-server.log", "w")
        p = subprocess.Popen(
            [
                llamacpp_bin(),
                "-m",
                str(path),
                "--port",
                str(LLAMACPP_PORT),
                "--host",
                "0.0.0.0",
                "-c",
                str(spec.context),
                "--alias",
                spec.alias,
                *spec.llamacpp_args,
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        (state_dir() / "llama-server.pid").write_text(str(p.pid))
        deadline = time.time() + 300
        while time.time() < deadline:
            try:
                if _get(f"http://127.0.0.1:{LLAMACPP_PORT}/health", timeout=3).get("status") == "ok":
                    return
            except Exception:
                pass
            time.sleep(2)
        raise RuntimeError("llama-server did not become healthy")
    elif spec.backend in ("cloud", "fake"):
        return
    else:
        raise NotImplementedError(f"backend {spec.backend} (Phase 4)")


def stop(spec: ModelSpec | None = None) -> None:
    if spec is None or spec.backend == "ollama":
        try:
            if spec is not None:
                _post(f"{OLLAMA_HOST}/api/generate", {"model": spec.ollama_model, "prompt": "", "keep_alive": 0}, 60)
            else:
                for m in _get(f"{OLLAMA_HOST}/api/ps").get("models", []):
                    _post(f"{OLLAMA_HOST}/api/generate", {"model": m["name"], "prompt": "", "keep_alive": 0}, 60)
        except Exception:
            pass
    if spec is None or spec.backend == "llamacpp":
        stop_llamacpp()


def reset(spec: ModelSpec) -> None:
    """Abort any in-progress generation by reloading the model (used after killed runs)."""
    if spec.backend in ("ollama", "llamacpp"):
        stop(spec)
        serve(spec)


def stop_llamacpp() -> None:
    pidf = state_dir() / "llama-server.pid"
    if pidf.exists():
        try:
            pid = int(pidf.read_text())
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
            else:
                os.kill(pid, 15)
        except Exception:
            pass
        pidf.unlink(missing_ok=True)


def pull(spec: ModelSpec) -> dict:
    if spec.backend == "ollama":
        subprocess.run(["ollama", "pull", spec.ollama_model or ""], check=False)
        return model_identity(spec)
    if spec.backend == "llamacpp":
        from hlab.util import sha256_file

        path = models_dir() / (spec.file or "")
        if not path.exists():
            raise FileNotFoundError(
                f"Place {spec.file} in {models_dir()} (e.g. `huggingface-cli download ... --local-dir`), then rerun."
            )
        return {"file": str(path), "sha256": sha256_file(path)}
    return {}


# --------------------------------------------------------------------------- probe
PROBE_TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the weather for a city",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
    },
}


def probe_via_gateway(gw, alias: str) -> dict:
    """Health, tokens/sec, tool-call probe, Anthropic endpoint check — through the gateway."""
    from hlab.gateway.manager import anthropic_messages, chat

    res: dict = {"model": alias}
    t0 = time.time()
    r = chat(
        gw,
        alias,
        [{"role": "user", "content": "Count from 1 to 20 separated by spaces. /no_think"}],
        max_tokens=200,
        temperature=0,
    )
    dt = time.time() - t0
    ct = (r.get("usage") or {}).get("completion_tokens") or 0
    res["healthy"] = bool(r.get("choices"))
    res["tokens_per_s"] = round(ct / dt, 1) if dt else None
    try:
        r = chat(
            gw,
            alias,
            [{"role": "user", "content": "What is the weather in Berlin? Use the tool."}],
            tools=[PROBE_TOOL],
            temperature=0,
            max_tokens=300,
        )
        calls = r["choices"][0]["message"].get("tool_calls") or []
        ok = (
            bool(calls)
            and calls[0]["function"]["name"] == "get_weather"
            and "berlin" in calls[0]["function"]["arguments"].lower()
        )
        res["tool_calling"] = "supported" if ok else "unsupported"
    except Exception as e:
        res["tool_calling"] = "unsupported"
        res["tool_error"] = repr(e)[:300]
    try:
        r = anthropic_messages(gw, alias, [{"role": "user", "content": "Say OK. /no_think"}], max_tokens=50)
        res["anthropic_endpoint"] = "ok" if r.get("content") else f"unexpected: {str(r)[:200]}"
    except Exception as e:
        res["anthropic_endpoint"] = f"error: {e!r}"[:300]
    return res
