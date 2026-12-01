import threading
import time
from types import SimpleNamespace

import pytest

import tcf_ai_service as svc


def _client(generate=None, stream=None):
    return SimpleNamespace(models=SimpleNamespace(
        generate_content=generate or (lambda **kw: SimpleNamespace(text="ok")),
        generate_content_stream=stream or (lambda **kw: iter([SimpleNamespace(text="a"), SimpleNamespace(text="b")])),
    ))


@pytest.fixture(autouse=True)
def _fast_retries(monkeypatch):
    monkeypatch.setenv("RESILIENCE_DELAY_SCALE", "0")


def test_no_more_calls_run_at_once_than_the_cap(monkeypatch):
    monkeypatch.setattr(svc, "_LLM_SLOTS", threading.BoundedSemaphore(2))
    lock = threading.Lock()
    state = {"now": 0, "max": 0}

    def slow(**kwargs):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.1)
        with lock:
            state["now"] -= 1
        return SimpleNamespace(text="ok")

    monkeypatch.setattr(svc, "_gemini_client", lambda: _client(generate=slow))
    results = []
    threads = [threading.Thread(target=lambda: results.append(svc._gemini_generate("x").text)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["ok"] * 8, "every call still completes: waiting, not failing"
    assert state["max"] == 2


def test_a_full_line_gives_a_clear_busy_error_without_retrying(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(svc, "_LLM_SLOTS", slots)
    monkeypatch.setattr(svc, "_LLM_QUEUE_WAIT_SECONDS", 0.1)
    calls = []
    monkeypatch.setattr(svc, "_gemini_client", lambda: _client(generate=lambda **kw: calls.append(1) or SimpleNamespace(text="ok")))
    slots.acquire()
    try:
        started = time.time()
        with pytest.raises(RuntimeError, match="busy"):
            svc._gemini_generate("x")
        assert time.time() - started < 1.0, "the busy error is not retried four times"
        assert calls == []
    finally:
        slots.release()


def test_a_retry_goes_back_in_line_instead_of_holding_the_slot(monkeypatch):
    monkeypatch.setattr(svc, "_LLM_SLOTS", threading.BoundedSemaphore(1))
    attempts = {"n": 0}

    def flaky(**kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("The read operation timed out")
        return SimpleNamespace(text="recovered")

    monkeypatch.setattr(svc, "_gemini_client", lambda: _client(generate=flaky))
    assert svc._gemini_generate("x").text == "recovered" and attempts["n"] == 2
    assert svc._LLM_SLOTS.acquire(timeout=0.1), "the slot is free again afterwards"
    svc._LLM_SLOTS.release()


def test_a_stream_holds_its_slot_only_while_it_is_being_read(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(svc, "_LLM_SLOTS", slots)
    monkeypatch.setattr(svc, "_gemini_client", lambda: _client())
    stream = svc._gemini_generate("x", stream=True)
    first = next(stream)
    assert first.text == "a"
    assert not slots.acquire(blocking=False), "held while the answer is still arriving"
    assert [c.text for c in stream] == ["b"]
    assert slots.acquire(blocking=False), "released once the stream is finished"
    slots.release()


def test_an_abandoned_stream_releases_its_slot(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(svc, "_LLM_SLOTS", slots)
    monkeypatch.setattr(svc, "_gemini_client", lambda: _client())
    stream = svc._gemini_generate("x", stream=True)
    next(stream)
    stream.close()
    assert slots.acquire(blocking=False)
    slots.release()


def test_default_cap_never_starves_one_learn_analysis():
    # One Learn analysis makes 6 calls at once; several students must be able to do it together.
    assert svc._LLM_SLOTS._initial_value >= 18
    assert svc._LLM_QUEUE_WAIT_SECONDS >= 120
