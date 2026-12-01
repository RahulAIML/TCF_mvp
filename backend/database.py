import os
from typing import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./tcf.db")

connect_args = {}
if DATABASE_URL.startswith("sqlite"):
  connect_args = {"check_same_thread": False, "timeout": 30}

_engine_kwargs = {"pool_pre_ping": True, "connect_args": connect_args}
if not DATABASE_URL.startswith("sqlite"):
  # Drop connections the host has already closed, and don't wait forever for a slot.
  _engine_kwargs.update(pool_size=5, max_overflow=10, pool_recycle=300, pool_timeout=30)
engine = create_engine(DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def script_key_migration_sql(dialect: str) -> str | None:
  """Widen stored_audio.script_key. Postgres enforces VARCHAR(64); SQLite does not."""
  if dialect == "postgresql":
    return "ALTER TABLE stored_audio ALTER COLUMN script_key TYPE TEXT"
  return None


def get_db() -> Generator:
  db = SessionLocal()
  try:
    yield db
  finally:
    db.close()


def run_postgres_migrations(db_engine) -> None:
  """
  Bring an older Postgres database up to date without ever waiting on a lock.

  ALTER TABLE needs an exclusive lock. Run at every start with no time limit, it queued behind requests that were
  still in flight, which froze the running server and the new one together (the new one never opened its port).
  Now each change runs only when it is needed (read from the catalog, which takes no table lock), in its own short
  transaction, and gives up after MIGRATION_LOCK_TIMEOUT instead of waiting.
  """
  lock_timeout = os.getenv("MIGRATION_LOCK_TIMEOUT", "5s")
  steps = [
    (
      "widen stored_audio.script_key",
      "SELECT 1 FROM information_schema.columns WHERE table_name = 'stored_audio' "
      "AND column_name = 'script_key' AND data_type <> 'text'",
      script_key_migration_sql("postgresql"),
    ),
    (
      "add users.name",
      "SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM information_schema.columns "
      "WHERE table_name = 'users' AND column_name = 'name')",
      "ALTER TABLE users ADD COLUMN name VARCHAR(100)",
    ),
  ]
  for label, needed_sql, alter_sql in steps:
    try:
      with db_engine.begin() as conn:
        conn.execute(text(f"SET LOCAL lock_timeout = '{lock_timeout}'"))
        if conn.execute(text(needed_sql)).first() is None:
          continue
        conn.execute(text(alter_sql))
        print(f"[db] migration applied: {label}", flush=True)
    except Exception as error:  # noqa: BLE001 - a busy table must not stop the server from starting
      print(f"[db] migration '{label}' skipped: {error}", flush=True)


def init_db() -> None:
  from models import (
    ExamAttempt, ListeningAttempt, User, WritingSession, TcfWritingSession,
    SpeakingSession, UserAudioResponse, QuestionValidation, LearnSession,
    PronunciationEvaluation, VocabularyWord, TtsAudioHistory, McpToken,
    SeenItem, ContentRegistry, PregenItem, ExamSlot, WritingEvalCache, StoredAudio,
  )

  Base.metadata.create_all(bind=engine)
  if engine.dialect.name == "postgresql":
    run_postgres_migrations(engine)
  import audio_store
  audio_store.forget_pitched_audio()
