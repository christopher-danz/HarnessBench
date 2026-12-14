"""Host environment facts for run manifests and `hlab doctor`."""

from __future__ import annotations

import glob
import platform
import shutil
import subprocess
import sys
from functools import lru_cache


def _run(cmd: list[str], timeout: int = 15) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


@lru_cache(maxsize=1)
def gpu_info() -> dict:
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
    cuda = ""
    head = _run(["nvidia-smi"])
    for line in head.splitlines():
        if "CUDA Version" in line:
            cuda = line.split("CUDA Version:")[1].split("|")[0].strip()
    gpus = [
        dict(zip(["name", "memory", "driver"], [x.strip() for x in line.split(",")], strict=False))
        for line in out.splitlines()
        if line
    ]
    return {"gpus": gpus, "driver": gpus[0]["driver"] if gpus else None, "cuda": cuda or None}


@lru_cache(maxsize=1)
def os_info() -> dict:
    info = {"platform": platform.platform(), "python": sys.version.split()[0]}
    rel = platform.release().lower()
    if "microsoft" in rel or "wsl" in rel:
        info["wsl"] = platform.release()
    elif sys.platform == "win32":
        info["wsl"] = _run(["wsl", "--version"]).replace("\x00", "").splitlines()[:1]
    return info


@lru_cache(maxsize=1)
def docker_info() -> dict:
    try:
        from hlab.docker_util import docker_client

        v = docker_client().version()
        return {"docker": v.get("Version"), "docker_os": v.get("Os")}
    except Exception as e:
        return {"docker": None, "error": repr(e)}


def on_ac_power() -> bool | None:
    """True/False if determinable, None if unknown (desktop / no battery)."""
    if sys.platform == "win32":
        out = _run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Battery).BatteryStatus"])
        if not out:
            return None  # no battery -> desktop
        # BatteryStatus 2 = on AC; 1 = discharging
        return out.splitlines()[0].strip() != "1"
    supplies = glob.glob("/sys/class/power_supply/*/online")
    if supplies:
        return any(open(p).read().strip() == "1" for p in supplies)
    # WSL: ask the Windows host
    if shutil.which("powershell.exe"):
        out = _run(["powershell.exe", "-NoProfile", "-Command", "(Get-CimInstance Win32_Battery).BatteryStatus"])
        if out:
            return out.splitlines()[0].strip() != "1"
    return None


def disk_free_gb(path: str = ".") -> float:
    return shutil.disk_usage(path).free / 1e9
