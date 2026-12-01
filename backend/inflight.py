"""Share one run between identical requests that arrive together.

A double click, a retry that fires while the first request is still running, or two tabs opening the same page
make the browser send the same generation request twice. Each costs a model call. Within `window` seconds of the
first one starting (and while it is still running) a second identical request waits for that run and returns its
result instead of starting another. A request that arrives later, or after the first finished, runs on its own,
so asking for a genuinely new item (a new prompt set, the next quiz) is never answered with the old one.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Hashable


class _Run:
  __slots__ = ("started", "done", "value", "error")

  def __init__(self) -> None:
    self.started = time.monotonic()
    self.done = threading.Event()
    self.value: Any = None
    self.error: BaseException | None = None


class Coalescer:
  def __init__(self, window: float = 2.0, wait_timeout: float = 150.0) -> None:
    self.window = window
    self.wait_timeout = wait_timeout
    self._lock = threading.Lock()
    self._runs: dict[Hashable, _Run] = {}
    self.joined = 0  # how many requests were answered by someone else's run (for tests and diagnostics)

  def run(self, key: Hashable, fn: Callable[[], Any]) -> Any:
    with self._lock:
      current = self._runs.get(key)
      if current is not None and not current.done.is_set() and time.monotonic() - current.started <= self.window:
        run, leader = current, False
        self.joined += 1
      else:
        run, leader = _Run(), True
        self._runs[key] = run
    if not leader:
      if not run.done.wait(self.wait_timeout):
        raise TimeoutError("The shared request took too long.")
      if run.error is not None:
        raise run.error
      return run.value
    try:
      run.value = fn()
      return run.value
    except BaseException as error:  # noqa: BLE001 - re-raised to the leader, and to every follower
      run.error = error
      raise
    finally:
      run.done.set()
      with self._lock:
        if self._runs.get(key) is run:
          del self._runs[key]
