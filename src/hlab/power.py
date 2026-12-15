"""Keep the host awake during experiments and detect host suspends (DECISIONS D29)."""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Iterator

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

# a poll loop iteration that took this much longer than planned means the host was suspended
SUSPEND_GAP_S = 60.0


@contextlib.contextmanager
def keep_awake() -> Iterator[bool]:
    """Ask Windows not to idle-sleep while the block runs. Yields whether the request was made.

    Explicit sleep (Start menu, lid, power button) still suspends the machine; that is detected per run
    via `suspended_during` and the run is repeated.
    """
    if sys.platform != "win32":
        yield False
        return
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    ok = bool(kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
    try:
        yield ok
    finally:
        kernel32.SetThreadExecutionState(ES_CONTINUOUS)


def suspended_during(last_tick: float, now: float, poll_s: float) -> bool:
    """Wall-clock time jumps across a suspend: a gap far beyond the poll interval means the host slept."""
    return now - last_tick > poll_s + SUSPEND_GAP_S
