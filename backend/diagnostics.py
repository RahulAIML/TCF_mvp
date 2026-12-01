"""Process facts that make a restart visible: how long this instance has been up and how much memory it holds.

Everything here reads the current process only (no database, no provider), so it is safe to call from the
liveness endpoints. Memory comes from /proc on Linux (Render); elsewhere it is simply reported as None.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any

START_TIME = time.time()
_logger_started = False
_logger_lock = threading.Lock()


def _proc_kb(field: str) -> int | None:
    try:
        with open("/proc/self/status", "r", encoding="ascii", errors="ignore") as handle:
            for line in handle:
                if line.startswith(field + ":"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def snapshot() -> dict[str, Any]:
    """Uptime in seconds, current and peak memory in MB, and the number of running threads."""
    import memory_guard

    rss = _proc_kb("VmRSS")
    peak = _proc_kb("VmHWM")
    return {
        "uptime_seconds": int(time.time() - START_TIME),
        "memory_mb": round(rss / 1024, 1) if rss else None,
        "memory_peak_mb": round(peak / 1024, 1) if peak else None,
        "memory_in_use_mb": round(memory_guard.used_mb(), 1),
        "memory_limit_mb": round(memory_guard.limit_mb()),
        "memory_level": memory_guard.level(),
        "threads": threading.active_count(),
    }


def line(prefix: str = "memory") -> str:
    s = snapshot()
    return (
        f"[process] {prefix}: pid={os.getpid()} uptime={s['uptime_seconds']}s "
        f"rss={s['memory_mb']}MB peak={s['memory_peak_mb']}MB threads={s['threads']}"
    )


def log_startup(commit: str) -> None:
    print(f"[process] started commit={commit} " + line("boot").split(": ", 1)[1], flush=True)


def start_memory_logger(interval_seconds: float = 120.0) -> None:
    """One log line every interval. After an unexpected restart, the last lines show what memory looked like."""
    global _logger_started
    with _logger_lock:
        if _logger_started or interval_seconds <= 0:
            return
        _logger_started = True

    def run() -> None:
        while True:
            time.sleep(interval_seconds)
            print(line(), flush=True)

    threading.Thread(target=run, name="memory-log", daemon=True).start()
