"""Memory management for a small server.

The container is killed when it goes over its memory limit, and everything running is lost. This module keeps the
process well under that: it makes Python hand freed memory back to the system, cleans up when memory gets high,
and turns away NEW heavy work (with a clear "busy" answer) before the limit is reached, instead of crashing.

The limit comes from the container's cgroup when readable, otherwise MEMORY_LIMIT_MB (default 512). After a
plan upgrade, set MEMORY_LIMIT_MB to the new size if the cgroup is not readable.
"""
from __future__ import annotations

import gc
import os
import threading
import time
from typing import Callable, List, Optional

MB = 1024 * 1024
HIGH_FRACTION = float(os.getenv("MEMORY_HIGH_FRACTION", "0.72"))
CRITICAL_FRACTION = float(os.getenv("MEMORY_CRITICAL_FRACTION", "0.86"))

_clearers: List[Callable[[], None]] = []
_lock = threading.Lock()
_last_release = 0.0
_cached: tuple[float, float] = (0.0, 0.0)  # (read_at, used_mb)
_last_level = "ok"
_watchdog_started = False


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="ascii", errors="ignore") as handle:
            return handle.read().strip()
    except OSError:
        return None


def _stat_value(text: Optional[str], key: str) -> int:
    for row in (text or "").splitlines():
        parts = row.split()
        if len(parts) == 2 and parts[0] == key and parts[1].isdigit():
            return int(parts[1])
    return 0


def _proc_status_kb(field: str) -> Optional[int]:
    text = _read("/proc/self/status") or ""
    for row in text.splitlines():
        if row.startswith(field + ":"):
            try:
                return int(row.split()[1])
            except (ValueError, IndexError):
                return None
    return None


def rss_mb() -> Optional[float]:
    kb = _proc_status_kb("VmRSS")
    return round(kb / 1024, 1) if kb else None


def peak_mb() -> Optional[float]:
    kb = _proc_status_kb("VmHWM")
    return round(kb / 1024, 1) if kb else None


def limit_mb() -> float:
    explicit = os.getenv("MEMORY_LIMIT_MB")
    if explicit:
        try:
            return float(explicit)
        except ValueError:
            pass
    v2 = _read("/sys/fs/cgroup/memory.max")
    if v2 and v2.isdigit():
        return int(v2) / MB
    v1 = _read("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    if v1 and v1.isdigit() and int(v1) < (1 << 50):
        return int(v1) / MB
    return 512.0


def _cgroup_working_set_mb() -> Optional[float]:
    """
    What the container really holds: usage minus file cache. Recently read files (audio) count toward the
    container's usage, but the system frees that cache on demand, so it must not make the server look full.
    """
    current = _read("/sys/fs/cgroup/memory.current")
    if current and current.isdigit():
        stat = _read("/sys/fs/cgroup/memory.stat")
        cache = _stat_value(stat, "inactive_file") + _stat_value(stat, "active_file")
        return max(0, int(current) - cache) / MB
    usage = _read("/sys/fs/cgroup/memory/memory.usage_in_bytes")
    if usage and usage.isdigit():
        stat = _read("/sys/fs/cgroup/memory/memory.stat")
        cache = _stat_value(stat, "total_inactive_file") + _stat_value(stat, "total_active_file")
        return max(0, int(usage) - cache) / MB
    return None


def used_mb(fresh: bool = False) -> float:
    """Memory in use by the whole container (ffmpeg included) when readable, else this process."""
    global _cached
    now = time.time()
    if not fresh and now - _cached[0] < 0.5:
        return _cached[1]
    value = _cgroup_working_set_mb()
    if value is None:
        value = rss_mb() or 0.0
    _cached = (now, value)
    return value


def level(fresh: bool = False) -> str:
    used, limit = used_mb(fresh), limit_mb()
    if used >= limit * CRITICAL_FRACTION:
        return "critical"
    if used >= limit * HIGH_FRACTION:
        return "high"
    return "ok"


# ── giving memory back ───────────────────────────────────────────────────────

def tune_allocator() -> None:
    """
    glibc keeps a separate heap per thread and holds freed memory, so a threaded Python server grows over time.
    Limit the heaps, and make large buffers (audio) use their own mappings that return to the system when freed.
    """
    try:
        import ctypes

        libc = ctypes.CDLL("libc.so.6")
        libc.mallopt(-8, 2)            # M_ARENA_MAX: at most two heaps
        libc.mallopt(-3, 1 << 20)      # M_MMAP_THRESHOLD: 1 MB and larger are mapped separately
        libc.mallopt(-1, 1 << 20)      # M_TRIM_THRESHOLD: give back free memory at the top of the heap early
    except (OSError, AttributeError):
        pass  # not glibc (Windows, macOS): nothing to tune


def release(force: bool = False) -> None:
    """Collect garbage and return freed heap pages to the system. Cheap enough to call after heavy work."""
    global _last_release
    now = time.time()
    with _lock:
        if not force and now - _last_release < 5.0:
            return
        _last_release = now
    gc.collect()
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def on_pressure(clearer: Callable[[], None]) -> None:
    """Register a function that empties a cache that can be rebuilt. Called when memory is high."""
    _clearers.append(clearer)


def _clear_caches() -> None:
    for clearer in list(_clearers):
        try:
            clearer()
        except Exception:  # noqa: BLE001 - cleanup must never fail the caller
            pass


# ── load shedding ────────────────────────────────────────────────────────────

class MemoryPressure(RuntimeError):
    """Raised instead of starting new heavy work while memory is critical."""


def should_refuse() -> bool:
    """
    True only when memory is critical even after cleaning up. New heavy work is turned away with a friendly
    message; work already running finishes, and memory drops again as it does.
    """
    if level() == "ok":
        return False
    _clear_caches()
    release(force=True)
    return level(fresh=True) == "critical"


def check_or_raise() -> None:
    if should_refuse():
        raise MemoryPressure("The server is busy right now. Please try again in a moment.")


# ── watchdog ─────────────────────────────────────────────────────────────────

def start_watchdog(interval_seconds: float = 30.0) -> None:
    """Every interval: clean up when memory is high, and tidy up quietly at least every two minutes."""
    global _watchdog_started, _last_level
    with _lock:
        if _watchdog_started or interval_seconds <= 0:
            return
        _watchdog_started = True

    def run() -> None:
        global _last_level
        last_tidy = time.time()
        while True:
            time.sleep(interval_seconds)
            try:
                state = level(fresh=True)
                if state != "ok":
                    _clear_caches()
                    release(force=True)
                    state = level(fresh=True)
                elif time.time() - last_tidy > 120:
                    release(force=True)
                    last_tidy = time.time()
                if state != _last_level:
                    print(
                        f"[memory] {_last_level} -> {state}: {used_mb(True):.0f} of {limit_mb():.0f} MB in use",
                        flush=True,
                    )
                    _last_level = state
            except Exception:  # noqa: BLE001 - the watchdog must keep running
                pass

    threading.Thread(target=run, name="memory-watchdog", daemon=True).start()
