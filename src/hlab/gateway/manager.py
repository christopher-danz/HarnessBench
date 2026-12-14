"""Host-side management of the gateway container (LiteLLM + hlab front proxy)."""

from __future__ import annotations

import json
import secrets
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from hlab.config.loader import repo_root, state_dir
from hlab.config.schemas import ModelSpec, Profile
from hlab.docker_util import docker_build, docker_client, ensure_networks

GATEWAY_CONTAINER = "hlab-gateway"
GATEWAY_ALIAS = "hlab-gateway"
INTERNAL_NETWORK = "hlab-internal"
GATEWAY_CONTEXT = Path(__file__).parent / "docker"


def gateway_image() -> str:
    """Tag = LiteLLM version + hash of the build context, so code changes rebuild the image."""
    from hlab.util import sha256_tree

    return f"hlab-gateway:1.113.4-{sha256_tree(GATEWAY_CONTEXT)[:10]}"


GATEWAY_IMAGE = gateway_image()
DEFAULT_BACKEND_URLS = {
    "ollama": "http://host.docker.internal:11434",
    "llamacpp": "http://host.docker.internal:8080",
    "vllm": "http://host.docker.internal:8000",
}


@dataclass
class GatewayState:
    url: str  # from the host
    internal_url: str  # from harness containers
    admin_token: str
    master_key: str
    models: list[str]
    cloud_models: list[str]
    log_dir: str
    config_hash: str
    litellm_version: str = "1.113.4"

    def save(self) -> None:
        (state_dir() / "gateway.json").write_text(json.dumps(asdict(self), indent=2))

    @classmethod
    def load(cls) -> GatewayState | None:
        p = state_dir() / "gateway.json"
        if not p.exists():
            return None
        return cls(**json.loads(p.read_text()))


def check_openrouter_pinned(spec: ModelSpec) -> None:
    """OpenRouter may route one model slug to different upstream providers (and quantizations) per call and
    falls back silently. For a reproducible experiment the upstream must be pinned (DECISIONS D25)."""
    routing = (spec.litellm_params.get("extra_body") or {}).get("provider") or {}
    if not routing.get("order") and not routing.get("only"):
        raise ValueError(
            f"model {spec.alias}: OpenRouter needs a pinned upstream, e.g. litellm_params: "
            "{extra_body: {provider: {order: [<provider>], allow_fallbacks: false}}}"
        )
    if routing.get("allow_fallbacks", True):
        raise ValueError(f"model {spec.alias}: set extra_body.provider.allow_fallbacks: false for OpenRouter")


def litellm_entry(spec: ModelSpec, backend_urls: dict[str, str]) -> dict:
    urls = {**DEFAULT_BACKEND_URLS, **backend_urls}
    if spec.backend == "ollama":
        params = {
            "model": f"openai/{spec.ollama_model}",
            "api_base": urls["ollama"].rstrip("/") + "/v1",
            "api_key": "ollama",
        }
    elif spec.backend in ("llamacpp", "vllm"):
        params = {
            "model": f"openai/{spec.alias}",
            "api_base": urls[spec.backend].rstrip("/") + "/v1",
            "api_key": "none",
        }
    elif spec.backend == "cloud":
        provider = spec.provider or "anthropic"
        if provider == "openrouter":
            check_openrouter_pinned(spec)
        params = {"model": f"{provider}/{spec.model_id}", "api_key": f"os.environ/{provider.upper()}_API_KEY"}
    elif spec.backend == "fake":
        params = {"model": "openai/fake", "mock_response": "Done.", "api_key": "x"}
    else:  # pragma: no cover
        raise ValueError(spec.backend)
    reserved = {"model", "api_key", "api_base"} & set(spec.litellm_params)
    if reserved:
        raise ValueError(f"model {spec.alias}: litellm_params may not set {sorted(reserved)}")
    params.update(spec.litellm_params)
    return {"model_name": spec.alias, "litellm_params": params, "model_info": {"hlab_backend": spec.backend}}


def litellm_config(models: list[ModelSpec], profile: Profile, master_key: str) -> dict:
    return {
        "model_list": [litellm_entry(m, profile.backend_urls) for m in models],
        "general_settings": {"master_key": master_key},
        "litellm_settings": {"drop_params": True, "request_timeout": 1800, "num_retries": 0},
    }


def build_gateway_image(quiet: bool = True) -> str:
    return docker_build(GATEWAY_CONTEXT, GATEWAY_IMAGE)


def _http_json(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"content-type": "application/json", **(headers or {})}
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def start_gateway(
    models: list[ModelSpec], profile: Profile, allow_cloud: bool = False, rebuild: bool = False
) -> GatewayState:
    """(Re)start the gateway container serving exactly ``models``."""
    from hlab.util import sha256_text

    client = docker_client()
    ensure_networks()
    cloud = [m for m in models if m.backend == "cloud"]
    if cloud and not allow_cloud:
        raise RuntimeError(f"cloud models {[m.alias for m in cloud]} need --allow-cloud")
    try:
        client.images.get(GATEWAY_IMAGE)
        if rebuild:
            raise LookupError
    except Exception:
        build_gateway_image()

    stop_gateway()
    master_key = "sk-hlab-master-" + secrets.token_hex(12)
    admin_token = secrets.token_hex(16)
    cfg = litellm_config(models, profile, master_key)
    cfg_dir = state_dir() / "gateway"
    cfg_dir.mkdir(exist_ok=True)
    cfg_text = yaml.safe_dump(cfg, sort_keys=True)
    (cfg_dir / "litellm.yaml").write_text(cfg_text)
    log_dir = state_dir() / "gateway_logs"
    log_dir.mkdir(exist_ok=True)

    env = {
        "HLAB_MASTER_KEY": master_key,
        "HLAB_ADMIN_TOKEN": admin_token,
        "HLAB_MODELS": ",".join(m.alias for m in models),
        "HLAB_CLOUD_MODELS": ",".join(m.alias for m in cloud),
    }
    env_file = repo_root() / ".env"
    if cloud and env_file.exists():  # cloud keys live only in the gateway environment
        for line in env_file.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()

    c = client.containers.run(
        GATEWAY_IMAGE,
        name=GATEWAY_CONTAINER,
        detach=True,
        environment=env,
        volumes={
            str(cfg_dir.resolve()): {"bind": "/config", "mode": "ro"},
            str(log_dir.resolve()): {"bind": "/logs", "mode": "rw"},
        },
        ports={"4000/tcp": ("127.0.0.1", profile.gateway_port)},
        extra_hosts={"host.docker.internal": "host-gateway"},
        labels={"hlab": "gateway"},
    )
    client.networks.get(INTERNAL_NETWORK).connect(c, aliases=[GATEWAY_ALIAS])
    st = GatewayState(
        url=f"http://127.0.0.1:{profile.gateway_port}",
        internal_url=f"http://{GATEWAY_ALIAS}:4000",
        admin_token=admin_token,
        master_key=master_key,
        models=[m.alias for m in models],
        cloud_models=[m.alias for m in cloud],
        log_dir=str(log_dir),
        config_hash=sha256_text(cfg_text.replace(master_key, "<key>")),
    )
    st.save()
    wait_healthy(st)
    return st


def wait_healthy(st: GatewayState, timeout: float = 180) -> None:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            h = _http_json(st.url + "/hlab/health", timeout=5)
            if h.get("litellm") == "ok":
                return
            last = h
        except Exception as e:
            last = e
        time.sleep(2)
    raise RuntimeError(f"gateway not healthy after {timeout}s: {last}")


def restart_gateway(st: GatewayState) -> None:
    """Hard-abort every in-flight backend generation: restarting the container drops LiteLLM's
    connections, and Ollama / llama.cpp cancel a generation when their client disconnects.
    Keys, config and network attachment survive the restart; run registrations do not (call
    only between runs)."""
    c = docker_client().containers.get(GATEWAY_CONTAINER)
    c.restart(timeout=5)
    wait_healthy(st)


def stop_gateway() -> None:
    client = docker_client()
    try:
        c = client.containers.get(GATEWAY_CONTAINER)
        c.remove(force=True)
    except Exception:
        pass


def gateway_running() -> GatewayState | None:
    st = GatewayState.load()
    if st is None:
        return None
    try:
        _http_json(st.url + "/hlab/health", timeout=3)
        return st
    except Exception:
        return None


def run_key(run_id: str) -> str:
    return f"hlabrun-{run_id}"


def register_run(
    st: GatewayState, run_id: str, model: str, budgets: dict, seed: int, fault: dict | None = None
) -> None:
    _http_json(
        st.url + "/hlab/runs",
        "POST",
        {"run_id": run_id, "model": model, "budgets": budgets, "seed": seed, "fault_injection": fault},
        {"x-hlab-admin": st.admin_token},
    )


def run_status(st: GatewayState, run_id: str) -> dict:
    try:
        return _http_json(st.url + f"/hlab/runs/{run_id}", headers={"x-hlab-admin": st.admin_token}, timeout=5)
    except urllib.error.HTTPError:
        return {}


def close_run(st: GatewayState, run_id: str) -> dict:
    return _http_json(st.url + f"/hlab/runs/{run_id}", "DELETE", headers={"x-hlab-admin": st.admin_token})


def run_log_path(st: GatewayState, run_id: str) -> Path:
    return Path(st.log_dir) / f"{run_id}.jsonl"


def chat(
    st: GatewayState, model: str, messages: list[dict], key: str | None = None, timeout: float = 300, **extra
) -> dict:
    return _http_json(
        st.url + "/v1/chat/completions",
        "POST",
        {"model": model, "messages": messages, **extra},
        {"authorization": f"Bearer {key or st.master_key}"},
        timeout=timeout,
    )


def anthropic_messages(st: GatewayState, model: str, messages: list[dict], timeout: float = 300, **extra) -> dict:
    return _http_json(
        st.url + "/v1/messages",
        "POST",
        {"model": model, "messages": messages, "max_tokens": extra.pop("max_tokens", 256), **extra},
        {"x-api-key": st.master_key, "anthropic-version": "2023-06-01"},
        timeout=timeout,
    )


def gateway_internal_ip() -> str | None:
    """The gateway's IP on hlab-internal: harness containers use it as DNS server (egress sinkhole)."""
    try:
        c = docker_client().containers.get(GATEWAY_CONTAINER)
        c.reload()
        return c.attrs["NetworkSettings"]["Networks"][INTERNAL_NETWORK]["IPAddress"] or None
    except Exception:
        return None


def egress_log_path(st: GatewayState) -> Path:
    return Path(st.log_dir) / "_egress.jsonl"


def egress_records(st: GatewayState, src_ip: str | None, t0: float, t1: float) -> list[dict]:
    """Sinkhole records from one container (by source IP) inside a time window."""
    from hlab.util import read_jsonl

    p = egress_log_path(st)
    if not src_ip or not p.exists():
        return []
    return [r for r in read_jsonl(p) if r.get("src") == src_ip and t0 - 1 <= r.get("ts", 0) <= t1 + 1]
