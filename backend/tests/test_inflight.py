"""Identical requests that arrive together share one generation; later ones run on their own."""
import threading
import time

import pytest

from inflight import Coalescer


def _parallel(n, fn):
  gate = threading.Barrier(n)
  out = [None] * n

  def work(i):
    gate.wait()
    try:
      out[i] = fn()
    except Exception as error:  # noqa: BLE001
      out[i] = error

  threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
  for t in threads:
    t.start()
  for t in threads:
    t.join(10)
  return out


def test_two_simultaneous_identical_requests_run_once():
  flight, calls = Coalescer(window=2.0), []

  def slow():
    calls.append(1)
    time.sleep(0.3)
    return {"n": len(calls)}

  results = _parallel(2, lambda: flight.run("k", slow))
  assert len(calls) == 1 and results[0] == results[1] == {"n": 1} and flight.joined == 1


def test_different_keys_do_not_share():
  flight, calls = Coalescer(), []
  _parallel(2, lambda: flight.run(object(), lambda: (calls.append(1), time.sleep(0.1))))
  assert len(calls) == 2


def test_a_request_after_the_first_finished_runs_again():
  flight, calls = Coalescer(), []
  for _ in range(2):
    flight.run("k", lambda: calls.append(1))
  assert len(calls) == 2


def test_a_request_outside_the_window_is_a_new_one_even_if_the_first_is_still_running():
  flight, calls = Coalescer(window=0.05), []
  release = threading.Event()
  first = threading.Thread(target=lambda: flight.run("k", lambda: (calls.append("a"), release.wait(3))))
  first.start()
  time.sleep(0.2)
  flight.run("k", lambda: calls.append("b"))
  release.set()
  first.join(5)
  assert calls == ["a", "b"]


def test_a_failure_reaches_every_waiter_and_is_not_cached():
  flight = Coalescer()

  def boom():
    time.sleep(0.2)
    raise RuntimeError("model down")

  results = _parallel(2, lambda: flight.run("k", boom))
  assert all(isinstance(r, RuntimeError) for r in results)
  assert flight.run("k", lambda: "fine") == "fine"


def test_writing_tasks_for_the_same_session_are_generated_once(client, monkeypatch):
  from routers import tcf_writing_routes as routes
  calls = []

  def fake(session_id=None):
    calls.append(session_id)
    time.sleep(0.4)
    return {"task1_prompt": "a", "task2_prompt": "b", "task3_prompt": "c"}

  monkeypatch.setattr(routes, "generate_tcf_writing_tasks", fake)
  results = _parallel(2, lambda: client.post("/tcf/generate-writing-tasks", json={"session_id": "dup-w"}).status_code)
  assert results == [200, 200] and calls == ["dup-w"]


def test_passage_quiz_requested_twice_at_once_is_generated_once(client, monkeypatch):
  from routers import passage_routes as routes
  calls = []

  def fake(level=None, session_id=None):
    calls.append((level, session_id))
    time.sleep(0.4)
    raise RuntimeError("stop after counting")  # a 503 is enough to count the calls

  monkeypatch.setattr(routes, "get_passage_quiz", fake)
  results = _parallel(2, lambda: client.post("/generate-passage-quiz", json={"level": "B1", "session_id": "dup-q"}).status_code)
  assert results == [503, 503] and len(calls) == 1


def test_vocabulary_generate_twice_at_once_is_generated_once(client, signup, monkeypatch):
  from routers import pronunciation_routes as routes
  headers = signup(client, f"vocab{time.time_ns()}@test.com")
  calls = []

  def fake(level, count, topic, language, session_id):
    calls.append(session_id)
    time.sleep(0.4)
    return [{"word": "bonjour", "meaning": "hello", "example": "Bonjour !"}]

  monkeypatch.setattr(routes, "take_vocabulary", fake)
  monkeypatch.setattr(routes, "_warm_guides", lambda *a, **k: None)
  body = {"level": "A1", "count": 1, "topic": "salutations", "language": "fr", "session_id": "dup-v"}
  results = _parallel(2, lambda: client.post("/api/pronunciation/vocabulary/generate", json=body, headers=headers).status_code)
  assert results == [200, 200] and calls == ["dup-v"]
