"""Docker helpers: client, networks, tar transfer and a container session with timed exec."""

from __future__ import annotations

import io
import shlex
import tarfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import docker
from docker.models.containers import Container

from hlab.power import suspended_during

INTERNAL_NETWORK = "hlab-internal"
AGENT_UID = 1000


@lru_cache(maxsize=1)
def docker_client() -> docker.DockerClient:
    return docker.from_env(timeout=600)


def docker_build(
    context: Path, tag: str, buildargs: dict[str, str] | None = None, nocache: bool = False, retries: int = 3
) -> str:
    """Build with the docker CLI (BuildKit, shared build cache). Retries transient registry errors."""
    import subprocess

    cmd = ["docker", "build", "-q", "-t", tag]
    for k, v in (buildargs or {}).items():
        cmd += ["--build-arg", f"{k}={v}"]
    if nocache:
        cmd.append("--no-cache")
    cmd.append(str(context))
    last = ""
    for attempt in range(retries):
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode == 0:
            return tag
        last = (p.stdout + p.stderr)[-2000:]
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"docker build {tag} failed:\n{last}")


def ensure_networks() -> None:
    client = docker_client()
    if not client.networks.list(names=[INTERNAL_NETWORK]):
        # internal=True: no route to the outside world, only containers on this network
        client.networks.create(INTERNAL_NETWORK, driver="bridge", internal=True, labels={"hlab": "1"})


def tar_dir(src: Path, arcroot: str = ".", uid: int = AGENT_UID) -> bytes:
    """Tar a host directory, owned by ``uid`` inside the container, LF-safe on Windows."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:

        def _filter(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
            if "__pycache__" in ti.name or ti.name.endswith(".pyc"):
                return None
            ti.uid = ti.gid = uid
            ti.uname = ti.gname = ""
            if ti.isdir() or ti.name.endswith((".sh",)) or ti.mode & 0o100:
                ti.mode = 0o755
            else:
                ti.mode = 0o644
            return ti

        tar.add(str(src), arcname=arcroot, filter=_filter)
    return buf.getvalue()


def mkdir_script(dest: str, uid: int = AGENT_UID) -> str:
    """Shell that creates ``dest`` and gives the agent every folder it created, not only the last one.

    ``mkdir -p`` alone leaves new parents (e.g. ``~/.cline`` for ``~/.cline/data/settings``) owned by root,
    so a harness cannot create siblings in them.
    """
    q = shlex.quote(dest)
    return (
        f'p={q}; top=""; while [ ! -e "$p" ]; do top="$p"; p=$(dirname "$p"); done; '
        f'mkdir -p {q} && {{ [ -z "$top" ] || chown -R {uid}:{uid} "$top"; }} && chown {uid}:{uid} {q}'
    )


def tar_files(files: dict[str, bytes | str], uid: int = AGENT_UID) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            if isinstance(data, str):
                data = data.encode("utf-8")
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.uid = ti.gid = uid
            ti.mode = 0o755 if name.endswith(".sh") else 0o644
            ti.mtime = int(time.time())
            tar.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def untar_to(stream_bytes: bytes, dest: Path, strip_first: bool = True) -> None:
    """Extract a docker get_archive tar (which has the dir name as top level) into dest."""
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(stream_bytes)) as tar:
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if strip_first:
                parts = parts[1:]
            if not parts:
                continue
            if any(p == ".." for p in parts) or m.issym() or m.islnk() or m.isdev():
                continue
            target = dest.joinpath(*parts)
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                f = tar.extractfile(m)
                if f is not None:
                    target.write_bytes(f.read())


@dataclass
class ExecResult:
    exit_code: int | None
    timed_out: bool
    aborted: str | None
    duration_s: float


class ContainerSession:
    """A long-lived container (``sleep infinity``) that the core and adapters exec into."""

    def __init__(self, container: Container):
        self.container = container
        self.api = docker_client().api

    # -- lifecycle -------------------------------------------------------------
    @classmethod
    def start(
        cls,
        image: str,
        *,
        name: str,
        network: str | None,
        env: dict[str, str] | None = None,
        cpus: float = 4.0,
        mem_gb: float = 8.0,
        user: str = "agent",
        labels: dict[str, str] | None = None,
        dns: list[str] | None = None,
    ) -> ContainerSession:
        client = docker_client()
        kwargs = dict(
            name=name,
            command=["sleep", "infinity"],
            detach=True,
            environment=env or {},
            user=user,
            working_dir="/workspace",
            nano_cpus=int(cpus * 1e9),
            mem_limit=f"{int(mem_gb * 1024)}m",
            labels={"hlab": "run", **(labels or {})},
            security_opt=["no-new-privileges"],
            pids_limit=1024,
        )
        if dns:
            kwargs["dns"] = dns
        if network is None:
            kwargs["network_mode"] = "none"
        else:
            kwargs["network"] = network
        c = client.containers.run(image, **kwargs)
        return cls(c)

    def ip(self, network: str = INTERNAL_NETWORK) -> str | None:
        try:
            self.container.reload()
            return self.container.attrs["NetworkSettings"]["Networks"][network]["IPAddress"] or None
        except Exception:
            return None

    def remove(self) -> None:
        try:
            self.container.remove(force=True)
        except Exception:
            pass

    # -- files -----------------------------------------------------------------
    def _mkdir(self, dest: str) -> None:
        self.exec_simple(["sh", "-c", mkdir_script(dest)], user="root")

    def put_dir(self, src: Path, dest: str) -> None:
        self._mkdir(dest)
        self.container.put_archive(dest, tar_dir(src))

    def put_files(self, dest: str, files: dict[str, bytes | str]) -> None:
        self._mkdir(dest)
        self.container.put_archive(dest, tar_files(files))

    def get_dir(self, src: str, dest: Path) -> None:
        bits, _ = self.container.get_archive(src)
        untar_to(b"".join(bits), dest)

    # -- exec ------------------------------------------------------------------
    def exec_simple(self, cmd: list[str] | str, user: str = "", env: dict | None = None, workdir: str | None = None):
        """Run to completion; returns (exit_code, combined_output)."""
        if isinstance(cmd, str):
            cmd = ["bash", "-lc", cmd]
        r = self.container.exec_run(cmd, user=user, environment=env, workdir=workdir, demux=False)
        return r.exit_code, (r.output or b"").decode("utf-8", errors="replace")

    def exec_stream(
        self,
        cmd: list[str] | str,
        *,
        stdout_path: Path,
        stderr_path: Path,
        timeout_s: float,
        env: dict[str, str] | None = None,
        user: str = "agent",
        workdir: str = "/workspace",
        abort_check: Callable[[], str | None] | None = None,
        poll_s: float = 2.0,
    ) -> ExecResult:
        """Run ``cmd`` streaming stdout/stderr to files.

        Stops (kills the container) on wall-clock timeout or when ``abort_check`` returns a reason.
        """
        if isinstance(cmd, str):
            cmd = ["bash", "-lc", cmd]
        ex = self.api.exec_create(self.container.id, cmd, user=user, environment=env, workdir=workdir)
        stream = self.api.exec_start(ex["Id"], stream=True, demux=True)
        stdout_path.parent.mkdir(parents=True, exist_ok=True)

        def pump():
            with open(stdout_path, "wb") as fo, open(stderr_path, "wb") as fe:
                try:
                    for out, err in stream:
                        if out:
                            fo.write(out)
                            fo.flush()
                        if err:
                            fe.write(err)
                            fe.flush()
                except Exception:
                    pass

        t = threading.Thread(target=pump, daemon=True)
        t0 = time.time()
        t.start()
        timed_out = False
        aborted = None
        last_tick = t0
        while t.is_alive():
            t.join(poll_s)
            if not t.is_alive():
                break
            now = time.time()
            if suspended_during(last_tick, now, poll_s):
                aborted = "host_suspended"  # the run is invalid; the experiment loop repeats it
            elif now - t0 > timeout_s:
                timed_out = True
            elif abort_check is not None:
                try:
                    aborted = abort_check()
                except Exception:  # a failed status poll must not end the run; the next poll retries
                    aborted = None
                if suspended_during(now, time.time(), poll_s):
                    aborted = "host_suspended"
            last_tick = time.time()
            if timed_out or aborted:
                try:
                    self.container.kill()
                except Exception:
                    pass
                t.join(30)
                break
        duration = time.time() - t0
        exit_code = None
        if not (timed_out or aborted):
            for _ in range(10):
                info = self.api.exec_inspect(ex["Id"])
                if not info.get("Running"):
                    exit_code = info.get("ExitCode")
                    break
                time.sleep(0.5)
        return ExecResult(exit_code=exit_code, timed_out=timed_out, aborted=aborted, duration_s=duration)
