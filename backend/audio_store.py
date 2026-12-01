"""Durable audio files.

Render's disk is wiped on every restart and is not shared between instances, so a URL that only
points at a local file 404s. Bytes are stored in Postgres (and cached on the local disk). The
serving route reads the database when the file is gone, and a listening question never returns a
URL whose bytes are not stored.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database import Base, SessionLocal, engine

logger = logging.getLogger("tcf.audio")

_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,180}$")
_ready = False


def _dir() -> str:
    from tcf_ai_service import AUDIO_STORAGE_PATH
    os.makedirs(AUDIO_STORAGE_PATH, exist_ok=True)
    return AUDIO_STORAGE_PATH


def safe_name(url_or_name: str) -> str | None:
    name = os.path.basename((url_or_name or "").split("?", 1)[0].strip())
    if not name or not _NAME.match(name) or name in (".", ".."):
        return None
    return name


def ensure_schema() -> None:
    global _ready
    if _ready:
        return
    import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _ready = True


def _path(name: str) -> str:
    return os.path.join(_dir(), name)


def stored_script_key(script_key: str | None) -> str | None:
    """A cache key that always fits VARCHAR(64). Longer keys are their sha256 hex digest."""
    if not script_key:
        return None
    if len(script_key) <= 64:
        return script_key
    return hashlib.sha256(script_key.encode("utf-8")).hexdigest()


def save(name: str, data: bytes, mime: str = "audio/mpeg", script_key: str | None = None) -> str:
    """Write `data` to the local cache and the database. Returns `/audio/<name>`.

    A database error is logged and does not fail the request: the file is already on disk,
    and the player can still be given the URL.
    """
    clean = safe_name(name)
    if clean is None or not data:
        raise ValueError("Invalid audio name or empty audio.")
    ensure_schema()
    key = stored_script_key(script_key)
    path = _path(clean)
    with open(path, "wb") as handle:
        handle.write(data)
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO stored_audio (name, script_key, mime, content, created_at) "
                "VALUES (:name, :key, :mime, :content, :now)"
            ),
            {"name": clean, "key": key, "mime": mime, "content": data, "now": datetime.utcnow()},
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        try:
            db.execute(
                text(
                    "UPDATE stored_audio SET content = :content, mime = :mime, script_key = COALESCE(:key, script_key) "
                    "WHERE name = :name"
                ),
                {"name": clean, "key": key, "mime": mime, "content": data},
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Could not update cached audio %s; the file is still being returned.", clean)
    except Exception:
        db.rollback()
        logger.exception("Could not store audio %s in the database; the file is still being returned.", clean)
    finally:
        db.close()
    return f"/audio/{clean}"


def available(url_or_name: str | None) -> bool:
    name = safe_name(url_or_name or "")
    if name is None:
        return False
    if os.path.isfile(_path(name)) and os.path.getsize(_path(name)) > 0:
        return True
    ensure_schema()
    db = SessionLocal()
    try:
        row = db.execute(text("SELECT 1 FROM stored_audio WHERE name = :name"), {"name": name}).first()
        return row is not None or _chunks_complete(db, name) is not None
    finally:
        db.close()


def load(url_or_name: str) -> tuple[bytes, str] | None:
    """Bytes and mime. Restores the local file from the database when the disk copy is gone."""
    name = safe_name(url_or_name)
    if name is None:
        return None
    path = _path(name)
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        with open(path, "rb") as handle:
            data = handle.read()
        return data, _mime_for(name)
    ensure_schema()
    db = SessionLocal()
    try:
        row = db.execute(
            text("SELECT content, mime FROM stored_audio WHERE name = :name"),
            {"name": name},
        ).first()
    finally:
        db.close()
    if row is None or not row[0]:
        return None
    data = bytes(row[0])
    mime = row[1] or _mime_for(name)
    try:
        with open(path, "wb") as handle:
            handle.write(data)
    except OSError as error:
        logger.warning("Could not restore %s to disk: %s", name, error)
    return data, mime


SINGLE_ROW_MAX = 4 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024


def save_file(name: str, src_path: str, mime: str = "audio/mpeg") -> str:
    """
    Move a finished recording into place and store it durably without ever holding all of it in memory.
    Small files are one database row; large ones are stored 1 MB at a time, one transaction per piece.
    `src_path` must be inside the audio folder so the move is a rename, not a copy.
    """
    clean = safe_name(name)
    if clean is None or not os.path.isfile(src_path) or os.path.getsize(src_path) == 0:
        raise ValueError("Invalid audio name or empty audio.")
    ensure_schema()
    dest = _path(clean)
    os.replace(src_path, dest)
    size = os.path.getsize(dest)
    if size <= SINGLE_ROW_MAX:
        with open(dest, "rb") as handle:
            return save(clean, handle.read(), mime)
    total = -(-size // CHUNK_BYTES)
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM stored_audio_chunks WHERE name = :name"), {"name": clean})
        db.commit()
        with open(dest, "rb") as handle:
            for index in range(total):
                db.execute(
                    text(
                        "INSERT INTO stored_audio_chunks (name, idx, total, mime, content, created_at) "
                        "VALUES (:name, :idx, :total, :mime, :content, :now)"
                    ),
                    {"name": clean, "idx": index, "total": total, "mime": mime,
                     "content": handle.read(CHUNK_BYTES), "now": datetime.utcnow()},
                )
                db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not store large audio %s in the database; the file is still being returned.", clean)
    finally:
        db.close()
    return f"/audio/{clean}"


def _chunks_complete(db, name: str) -> tuple[int, str] | None:
    """(number of pieces, mime) when every piece of a large recording is stored, else None."""
    head = db.execute(
        text("SELECT total, mime FROM stored_audio_chunks WHERE name = :name AND idx = 0"), {"name": name}
    ).first()
    if head is None:
        return None
    have = db.execute(text("SELECT COUNT(*) FROM stored_audio_chunks WHERE name = :name"), {"name": name}).scalar()
    return (int(head[0]), head[1] or _mime_for(name)) if have == head[0] else None


def _restore_from_chunks(name: str, path: str) -> str | None:
    """Rebuild a large recording on disk one piece at a time. Returns its mime, or None if it is not all there."""
    db = SessionLocal()
    part = f"{path}.part"
    try:
        found = _chunks_complete(db, name)
        if found is None:
            return None
        total, mime = found
        with open(part, "wb") as out:
            for index in range(total):
                row = db.execute(
                    text("SELECT content FROM stored_audio_chunks WHERE name = :name AND idx = :idx"),
                    {"name": name, "idx": index},
                ).first()
                if row is None:
                    raise OSError("missing piece")
                out.write(bytes(row[0]))
        os.replace(part, path)
        return mime
    except OSError as error:
        logger.warning("Could not restore large audio %s: %s", name, error)
        try:
            os.remove(part)
        except OSError:
            pass
        return None
    finally:
        db.close()


def sweep_partials(max_age_seconds: float = 3600.0) -> int:
    """Remove temporary files left behind by a job that was cut off. Returns how many were removed."""
    import time

    removed = 0
    folder = _dir()
    for entry in os.listdir(folder):
        if entry.endswith(".part"):
            full = os.path.join(folder, entry)
            try:
                if time.time() - os.path.getmtime(full) > max_age_seconds:
                    os.remove(full)
                    removed += 1
            except OSError:
                pass
    return removed


def ensure_local(url_or_name: str) -> tuple[str, str] | None:
    """Path and mime of the recording on disk. If the disk copy is gone it is restored from the database first.

    The caller streams the file, so a long recording is never held in memory for the whole response.
    Returns None when there is no such recording or it cannot be put on disk.
    """
    name = safe_name(url_or_name)
    if name is None:
        return None
    path = _path(name)
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        return path, _mime_for(name)
    ensure_schema()
    db = SessionLocal()
    try:
        row = db.execute(
            text("SELECT content, mime FROM stored_audio WHERE name = :name"),
            {"name": name},
        ).first()
    finally:
        db.close()
    if row is None or not row[0]:
        mime = _restore_from_chunks(name, path)
        return (path, mime) if mime else None
    mime = row[1] or _mime_for(name)
    part = f"{path}.part"
    try:
        with open(part, "wb") as handle:
            handle.write(bytes(row[0]))
        os.replace(part, path)
    except OSError as error:
        logger.warning("Could not restore %s to disk: %s", name, error)
        return None
    finally:
        row = None
    return path, mime


def find_by_script(script_key: str) -> str | None:
    script_key = stored_script_key(script_key)
    if not script_key:
        return None
    ensure_schema()
    db = SessionLocal()
    try:
        row = db.execute(
            text("SELECT name FROM stored_audio WHERE script_key = :key ORDER BY created_at DESC LIMIT 1"),
            {"key": script_key},
        ).first()
    finally:
        db.close()
    if row is None:
        return None
    return f"/audio/{row[0]}"


def _mime_for(name: str) -> str:
    return "audio/wav" if name.endswith(".wav") else "audio/mpeg"


def forget_pitched_audio() -> None:
    """Delete cached clips made with the ±4 semitone shift. User rows are left in place.

    The script key is a hash, so old files cannot be told apart from new ones. This runs once,
    recorded in content_registry, and then leaves every later recording alone.
    """
    marker = hashlib.sha256(b"adult-natural-v1").hexdigest()
    ensure_schema()
    db = SessionLocal()
    names: list[str] = []
    try:
        already = db.execute(
            text("SELECT 1 FROM content_registry WHERE fingerprint = :fp"),
            {"fp": marker},
        ).first()
        if already:
            return
        names = [row[0] for row in db.execute(text("SELECT name FROM stored_audio")).fetchall()]
        db.execute(text("DELETE FROM stored_audio"))
        db.execute(
            text(
                "INSERT INTO content_registry (fingerprint, module, simhash, created_at) "
                "VALUES (:fp, 'system', NULL, :now)"
            ),
            {"fp": marker, "now": datetime.utcnow()},
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not drop the pitched audio cache")
        return
    finally:
        db.close()
    folder = _dir()
    for name in names:
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
    logger.info("Dropped %d pitched audio files", len(names))
