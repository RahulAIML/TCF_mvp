import time
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

import database


class _Result:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _FakePostgres:
    """Stands in for the engine: records every statement and answers the 'is this change needed?' checks."""

    def __init__(self, widen_needed=False, name_needed=False, fail_on=None):
        self.statements = []
        self.transactions = 0
        self.widen_needed, self.name_needed, self.fail_on = widen_needed, name_needed, fail_on
        self.dialect = type("D", (), {"name": "postgresql"})()

    @contextmanager
    def begin(self):
        self.transactions += 1
        yield self

    def execute(self, statement):
        sql = " ".join(str(statement).split())
        self.statements.append(sql)
        if sql.startswith("SELECT 1 FROM information_schema") and "stored_audio" in sql:
            return _Result((1,) if self.widen_needed else None)
        if sql.startswith("SELECT 1 WHERE NOT EXISTS"):
            return _Result((1,) if self.name_needed else None)
        if sql.startswith("ALTER") and self.fail_on and self.fail_on in sql:
            raise RuntimeError("canceling statement due to lock timeout")
        return _Result(None)

    def altered(self):
        return [s for s in self.statements if s.startswith("ALTER")]


def test_an_up_to_date_database_is_never_altered():
    fake = _FakePostgres()
    database.run_postgres_migrations(fake)
    assert fake.altered() == [], "no exclusive lock is taken when nothing needs changing"
    assert fake.transactions == 2


def test_every_change_gives_up_on_a_lock_instead_of_waiting(monkeypatch):
    monkeypatch.delenv("MIGRATION_LOCK_TIMEOUT", raising=False)
    fake = _FakePostgres(widen_needed=True, name_needed=True)
    database.run_postgres_migrations(fake)
    timeouts = [s for s in fake.statements if s.startswith("SET LOCAL lock_timeout")]
    assert len(timeouts) == 2 and all("'5s'" in s for s in timeouts)
    first_in_each = [fake.statements[0], fake.statements[fake.statements.index(timeouts[0]) + 3]]
    assert all(s.startswith("SET LOCAL lock_timeout") for s in first_in_each), "the timeout is set before any ALTER"


def test_changes_that_are_needed_are_still_applied():
    fake = _FakePostgres(widen_needed=True, name_needed=True)
    database.run_postgres_migrations(fake)
    assert fake.altered() == [
        "ALTER TABLE stored_audio ALTER COLUMN script_key TYPE TEXT",
        "ALTER TABLE users ADD COLUMN name VARCHAR(100)",
    ]


def test_a_locked_table_is_skipped_and_the_rest_still_run(capsys):
    fake = _FakePostgres(widen_needed=True, name_needed=True, fail_on="stored_audio")
    database.run_postgres_migrations(fake)
    out = capsys.readouterr().out
    assert "skipped" in out and "lock timeout" in out
    assert any("users ADD COLUMN" in s for s in fake.altered()), "a later change is not blocked by the earlier one"


def test_sqlite_never_runs_the_postgres_migrations(monkeypatch):
    def boom(_engine):
        raise AssertionError("must not run on SQLite")

    monkeypatch.setattr(database, "run_postgres_migrations", boom)
    database.init_db()


# ── The server opens its port even if the database step is stuck ─────────────

def test_startup_serves_even_if_the_database_step_hangs(monkeypatch, capsys):
    import main

    monkeypatch.setattr(main, "init_db", lambda: time.sleep(3))
    monkeypatch.setattr(main, "DB_INIT_TIMEOUT", 0.3)
    started = time.time()
    with TestClient(main.app) as client:
        elapsed = time.time() - started
        assert client.get("/api/version").status_code == 200
    assert elapsed < 2.0, f"startup waited {elapsed:.1f}s for a stuck database step"
    assert "serving anyway" in capsys.readouterr().out


def test_startup_survives_a_failing_database_step(monkeypatch, capsys):
    import main

    def broken():
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(main, "init_db", broken)
    with TestClient(main.app) as client:
        assert client.get("/api/health").status_code == 200
    time.sleep(0.2)
    assert "init_db failed" in capsys.readouterr().out


def test_startup_is_unchanged_when_the_database_step_is_quick(monkeypatch):
    import main

    calls = []
    monkeypatch.setattr(main, "init_db", lambda: calls.append(1))
    with TestClient(main.app) as client:
        assert client.get("/api/version").status_code == 200
    assert calls == [1]
