"""GPU telemetry: 1 Hz NVML sampler writing telemetry.csv, plus energy integration (SPEC §8 cat. 4)."""

from __future__ import annotations

import csv
import threading
import time
from pathlib import Path

FIELDS = ["ts", "gpu", "util_pct", "vram_used_mb", "power_w", "temp_c", "sm_clock_mhz", "throttle_reasons"]
# NVML clock-event reason bits that indicate real throttling (not idle / app clocks)
# 0x8 hw slowdown, 0x20 sw thermal, 0x40 hw thermal, 0x80 hw power brake
THROTTLE_MASK = 0x8 | 0x20 | 0x40 | 0x80
# 0x4 sw power cap: the normal steady state of a power-limited (e.g. Max-Q laptop) GPU under load.
# Recorded separately; it does not make runs incomparable the way thermal throttling does.
POWER_CAP_BIT = 0x4


class GpuSampler:
    def __init__(self, out_csv: Path, interval_s: float = 1.0):
        self.out_csv = out_csv
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.available = False
        self.error: str | None = None

    def __enter__(self) -> GpuSampler:
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def start(self) -> None:
        try:
            import pynvml

            pynvml.nvmlInit()
            self._nv = pynvml
            self._handles = [pynvml.nvmlDeviceGetHandleByIndex(i) for i in range(pynvml.nvmlDeviceGetCount())]
            self.available = bool(self._handles)
        except Exception as e:
            self.error = repr(e)
            self.available = False
        self.out_csv.parent.mkdir(parents=True, exist_ok=True)
        with open(self.out_csv, "w", newline="") as f:
            csv.writer(f).writerow(FIELDS)
        if self.available:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def _sample(self) -> list[list]:
        nv = self._nv
        rows = []
        now = time.time()
        for i, h in enumerate(self._handles):

            def q(fn, *a, default=None, h=h):
                try:
                    return fn(h, *a)
                except Exception:
                    return default

            util = q(nv.nvmlDeviceGetUtilizationRates)
            mem = q(nv.nvmlDeviceGetMemoryInfo)
            power = q(nv.nvmlDeviceGetPowerUsage)
            temp = q(nv.nvmlDeviceGetTemperature, nv.NVML_TEMPERATURE_GPU)
            clock = q(nv.nvmlDeviceGetClockInfo, nv.NVML_CLOCK_SM)
            reasons = q(
                getattr(nv, "nvmlDeviceGetCurrentClocksEventReasons", None)
                or nv.nvmlDeviceGetCurrentClocksThrottleReasons
            )
            rows.append(
                [
                    round(now, 3),
                    i,
                    util.gpu if util else "",
                    round(mem.used / 2**20) if mem else "",
                    round(power / 1000.0, 2) if power is not None else "",
                    temp if temp is not None else "",
                    clock if clock is not None else "",
                    reasons if reasons is not None else "",
                ]
            )
        return rows

    def _loop(self) -> None:
        with open(self.out_csv, "a", newline="") as f:
            w = csv.writer(f)
            while not self._stop.is_set():
                w.writerows(self._sample())
                f.flush()
                self._stop.wait(self.interval_s)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)


def summarize(csv_path: Path) -> dict:
    """Energy (trapezoid integration of power over time), peak VRAM, mean util, throttling."""
    if not csv_path.exists():
        return {}
    by_gpu: dict[str, list[dict]] = {}
    with open(csv_path, newline="") as f:
        for row in csv.DictReader(f):
            by_gpu.setdefault(row["gpu"], []).append(row)
    if not by_gpu:
        return {"telemetry_samples": 0}
    energy_j = 0.0
    peak_vram = 0.0
    utils: list[float] = []
    temps: list[float] = []
    throttled_samples = 0
    power_capped = 0
    n = 0
    for rows in by_gpu.values():
        prev_t = prev_p = None
        for r in rows:
            n += 1
            t = float(r["ts"])
            p = float(r["power_w"]) if r["power_w"] else None
            if p is not None and prev_p is not None and prev_t is not None:
                energy_j += (t - prev_t) * (p + prev_p) / 2
            if p is not None:
                prev_t, prev_p = t, p
            if r["vram_used_mb"]:
                peak_vram = max(peak_vram, float(r["vram_used_mb"]))
            if r["util_pct"]:
                utils.append(float(r["util_pct"]))
            if r["temp_c"]:
                temps.append(float(r["temp_c"]))
            if r["throttle_reasons"]:
                bits = int(float(r["throttle_reasons"]))
                throttled_samples += bool(bits & THROTTLE_MASK)
                power_capped += bool(bits & POWER_CAP_BIT)
    return {
        "telemetry_samples": n,
        "energy_wh": energy_j / 3600.0,
        "peak_vram_mb": peak_vram or None,
        "mean_gpu_util": sum(utils) / len(utils) if utils else None,
        "max_gpu_temp_c": max(temps) if temps else None,
        "throttled_samples": throttled_samples,
        "power_capped_samples": power_capped,
        "throttled": throttled_samples > 0,
    }
