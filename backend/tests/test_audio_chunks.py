import glob
import os
import tracemalloc
import uuid

import pytest
from sqlalchemy import text

import audio_store
import content_bank
import tts_service as ts


def _frame(i: int) -> bytes:
    return b"\xff\xfb\x90\x00" + bytes([i % 250 + 1]) * 413


def _chunk_rows(name):
    with content_bank.engine.begin() as conn:
        return conn.execute(text("SELECT COUNT(*) FROM stored_audio_chunks WHERE name = :n"), {"n": name}).scalar()


def _temp_file(size_mb: float) -> str:
    path = os.path.join(audio_store._dir(), f".long_{uuid.uuid4().hex}.part")
    with open(path, "wb") as handle:
        for i in range(int(size_mb * 4)):
            handle.write(os.urandom(256 * 1024))
    return path


@pytest.fixture()
def name():
    return f"tts_fr-FR-male-1_{uuid.uuid4().hex[:8]}.mp3"


# ── Large recordings are stored a piece at a time ────────────────────────────

def test_large_recording_is_stored_in_one_megabyte_pieces(app, name):
    path = _temp_file(9)
    original = open(path, "rb").read()
    url = audio_store.save_file(name, path, "audio/mpeg")
    assert url == f"/audio/{name}" and not os.path.exists(path), "the temporary file was moved, not copied"
    assert _chunk_rows(name) == 9
    assert open(audio_store._path(name), "rb").read() == original


def test_small_recording_is_a_single_row(app, name):
    path = _temp_file(1)
    audio_store.save_file(name, path, "audio/mpeg")
    assert _chunk_rows(name) == 0
    os.remove(audio_store._path(name))
    assert audio_store.ensure_local(name) is not None, "restored from the single row"


def test_large_recording_is_restored_after_a_restart_wiped_the_disk(app, name):
    path = _temp_file(6)
    original = open(path, "rb").read()
    audio_store.save_file(name, path, "audio/mpeg")
    os.remove(audio_store._path(name))
    restored, mime = audio_store.ensure_local(name)
    assert open(restored, "rb").read() == original and mime == "audio/mpeg"
    assert not os.path.exists(restored + ".part")


def test_large_recording_is_served_after_a_restart(client, name):
    path = _temp_file(5)
    original = open(path, "rb").read()
    audio_store.save_file(name, path, "audio/mpeg")
    os.remove(audio_store._path(name))
    assert audio_store.available(name) is True
    got = client.get(f"/audio/{name}")
    assert got.status_code == 200 and got.content == original
    assert client.head(f"/audio/{name}").status_code == 200


def test_an_incomplete_set_of_pieces_is_never_served_as_audio(client, name):
    path = _temp_file(6)
    audio_store.save_file(name, path, "audio/mpeg")
    os.remove(audio_store._path(name))
    with content_bank.engine.begin() as conn:
        conn.execute(text("DELETE FROM stored_audio_chunks WHERE name = :n AND idx = 3"), {"n": name})
    assert audio_store.available(name) is False
    assert audio_store.ensure_local(name) is None
    assert client.get(f"/audio/{name}").status_code == 404


def test_empty_or_missing_files_are_refused(app, name):
    with pytest.raises(ValueError):
        audio_store.save_file(name, os.path.join(audio_store._dir(), "nope.part"), "audio/mpeg")


def test_leftover_temporary_files_are_swept(app):
    old = os.path.join(audio_store._dir(), f".long_{uuid.uuid4().hex}.part")
    fresh = os.path.join(audio_store._dir(), f".long_{uuid.uuid4().hex}.part")
    for p in (old, fresh):
        open(p, "wb").write(b"x")
    os.utime(old, (1, 1))
    assert audio_store.sweep_partials(3600) >= 1
    assert not os.path.exists(old) and os.path.exists(fresh)
    os.remove(fresh)


# ── The finished recording never sits in memory ──────────────────────────────

@pytest.fixture()
def fake_pieces(monkeypatch):
    monkeypatch.setattr(ts.time, "sleep", lambda _s: None)
    count = {"n": 0}

    def piece(text_, voice, polish=True):
        count["n"] += 1
        data = b"".join(_frame(count["n"] + i) for i in range(2000))  # about 830 KB of audio per piece
        return {"data": data, "extension": "mp3", "mime_type": "audio/mpeg", "provider": "gemini"}

    monkeypatch.setattr(ts, "_generate_via_gemini", piece)
    return count


def _forty_thousand():
    return " ".join(f"Voici la phrase numéro {i}, qui parle du quartier et de ses habitants." for i in range(700))[:40000]


def test_forty_thousand_characters_never_hold_the_recording_in_memory(app, fake_pieces):
    tracemalloc.start()
    url = ts.generate_tts_audio(_forty_thousand(), "fr-FR-male-1")
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    size = os.path.getsize(audio_store._path(url.split("/")[-1]))
    assert size > 15 * 1024 * 1024, "about 18 MB of audio was produced"
    assert fake_pieces["n"] >= 20
    assert peak < 12 * 1024 * 1024, f"peak allocation {peak / 2**20:.1f} MB; holding the whole file would be over 36 MB"


def test_the_finished_long_recording_is_complete_and_durable(app, fake_pieces):
    url = ts.generate_tts_audio(_forty_thousand(), "fr-FR-male-1")
    name = url.split("/")[-1]
    assert _chunk_rows(name) >= 15
    os.remove(audio_store._path(name))
    path, _ = audio_store.ensure_local(name)
    assert os.path.getsize(path) == fake_pieces["n"] * 2000 * 417


def test_a_failed_long_recording_leaves_no_temporary_file(app, monkeypatch):
    monkeypatch.setattr(ts.time, "sleep", lambda _s: None)

    def down(text_, voice, polish=True):
        raise RuntimeError("provider down")

    monkeypatch.setattr(ts, "_generate_via_gemini", down)
    before = set(glob.glob(os.path.join(audio_store._dir(), ".long_*")))
    with pytest.raises(RuntimeError, match="Audio generation failed"):
        ts.generate_tts_audio(_forty_thousand()[:6000], "fr-FR-male-1")
    assert set(glob.glob(os.path.join(audio_store._dir(), ".long_*"))) == before


def test_the_bytes_wrapper_still_works_and_cleans_up(app, fake_pieces):
    before = set(glob.glob(os.path.join(audio_store._dir(), ".long_*")))
    result = ts.synthesize_long(_forty_thousand()[:4000], "fr-FR-male-1")
    assert result["extension"] == "mp3" and len(result["data"]) > 400_000
    assert set(glob.glob(os.path.join(audio_store._dir(), ".long_*"))) == before
