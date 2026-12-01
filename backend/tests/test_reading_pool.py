"""C1/C2 reading is served from a small stock that is topped up in the background after every serve."""
import itertools
import time

import content_bank
import reading_service as rs

_names = itertools.count()


def _pool(app, lazy):
  name = f"t_lazy_{next(_names)}_{time.time_ns()}"
  made = []

  def produce(key):
    made.append(key)
    return {"text": f"texte {name} {key} {len(made)} {time.time_ns()}", "key": key}

  pool = content_bank.DurablePool(
    name, produce, target=5, warm_keys=("C1",), module=name,
    fingerprint_of=lambda item: item["text"], lazy_targets=lazy,
  )
  return pool, made


def _wait(predicate, seconds=10):
  end = time.time() + seconds
  while time.time() < end:
    if predicate():
      return True
    time.sleep(0.05)
  return False


def test_refill_soon_tops_up_to_the_lazy_target_even_when_warmup_is_off(app, monkeypatch):
  import pregen_pool
  monkeypatch.setattr(pregen_pool, "_ENABLED", False)
  pool, made = _pool(app, {"C1": 2})
  for _ in range(4):  # one job at a time: repeated calls never pile up more than the target
    pool.refill_soon("C1")
    time.sleep(0.05)
  assert _wait(lambda: pool.stats().get("C1", {}).get("ready", 0) == 2)
  time.sleep(0.3)
  assert pool.stats()["C1"]["ready"] == 2 and len(made) == 2


def test_levels_without_a_lazy_target_are_never_generated(app, monkeypatch):
  import pregen_pool
  monkeypatch.setattr(pregen_pool, "_ENABLED", False)
  pool, made = _pool(app, {"C1": 2})
  pool.refill_soon("A1")
  time.sleep(0.3)
  assert made == []


def test_a_serve_is_replaced_one_for_one(app, monkeypatch):
  import pregen_pool
  monkeypatch.setattr(pregen_pool, "_ENABLED", False)
  pool, made = _pool(app, {"C2": 2})
  for _ in range(2):  # each serve asks once; one job runs at a time
    pool.refill_soon("C2")
    assert _wait(lambda: pool.stats().get("C2", {}).get("ready", 0) >= 1 and pool._in_flight.get("C2", 0) == 0)
  assert pool.stats()["C2"]["ready"] == 2
  assert pool.take("C2") is not None  # instant: it is already stored
  pool.refill_soon("C2")
  assert _wait(lambda: pool.stats()["C2"]["ready"] == 2 and len(made) == 3)


def test_reading_c1_and_c2_have_a_pool_target():
  assert rs._READING_POOL.lazy_targets.get("C1", 0) >= 1
  assert rs._READING_POOL.lazy_targets.get("C2", 0) >= 1
  assert "A1" not in rs._READING_POOL.lazy_targets


def test_serving_a_reading_question_asks_for_a_refill(app, monkeypatch):
  asked = []
  monkeypatch.setattr(rs._READING_POOL, "refill_soon", lambda key: asked.append(key))
  monkeypatch.setattr(rs._READING_POOL, "take", lambda key: None)
  monkeypatch.setattr(rs, "produce_reading_question", lambda level, number=None: rs._offline_reading(level))
  rs.get_reading_question(31, "pool-sess-1", "C1")
  assert asked == ["C1"]
