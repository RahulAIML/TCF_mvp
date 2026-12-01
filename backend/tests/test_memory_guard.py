import os
import uuid

import pytest

import audio_store
import limits
import memory_guard as mg
import tcf_ai_service as svc
import tts_jobs


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(mg, "_cached", (0.0, 0.0))
    monkeypatch.setattr(mg, "_last_release", 0.0)
    monkeypatch.setattr(mg, "_clearers", [])
    monkeypatch.delenv("MEMORY_LIMIT_MB", raising=False)


def _usage(monkeypatch, mb, limit=512.0):
    monkeypatch.setattr(mg, "used_mb", lambda fresh=False: mb)
    monkeypatch.setattr(mg, "limit_mb", lambda: limit)


# ── Levels ───────────────────────────────────────────────────────────────────

def test_levels_follow_the_share_of_the_limit_in_use(monkeypatch):
    _usage(monkeypatch, 200)
    assert mg.level() == "ok"
    _usage(monkeypatch, 400)   # 78%
    assert mg.level() == "high"
    _usage(monkeypatch, 460)   # 90%
    assert mg.level() == "critical"


def test_a_bigger_server_gets_proportionally_more_room(monkeypatch):
    _usage(monkeypatch, 400, limit=2048.0)
    assert mg.level() == "ok"


def test_limit_comes_from_the_environment_then_the_container_then_512(monkeypatch):
    monkeypatch.setattr(mg, "_read", lambda path: None)
    assert mg.limit_mb() == 512.0
    monkeypatch.setattr(mg, "_read", lambda path: "2147483648" if path.endswith("memory.max") else None)
    assert mg.limit_mb() == 2048.0
    monkeypatch.setenv("MEMORY_LIMIT_MB", "1024")
    assert mg.limit_mb() == 1024.0


def test_unlimited_cgroup_value_is_ignored(monkeypatch):
    monkeypatch.setattr(mg, "_read", lambda path: "9223372036854771712" if "limit_in_bytes" in path else None)
    assert mg.limit_mb() == 512.0


def test_working_set_excludes_all_reclaimable_file_cache(monkeypatch):
    files = {
        "/sys/fs/cgroup/memory.current": str(300 * mg.MB),
        "/sys/fs/cgroup/memory.stat": f"anon 1\ninactive_file {60 * mg.MB}\nactive_file {40 * mg.MB}",
    }
    monkeypatch.setattr(mg, "_read", lambda path: files.get(path))
    assert round(mg._cgroup_working_set_mb()) == 200


def test_working_set_on_the_older_container_layout(monkeypatch):
    files = {
        "/sys/fs/cgroup/memory/memory.usage_in_bytes": str(400 * mg.MB),
        "/sys/fs/cgroup/memory/memory.stat": f"total_inactive_file {100 * mg.MB}\ntotal_active_file {50 * mg.MB}",
    }
    monkeypatch.setattr(mg, "_read", lambda path: files.get(path))
    assert round(mg._cgroup_working_set_mb()) == 250


def test_without_container_files_the_process_size_is_used(monkeypatch):
    monkeypatch.setattr(mg, "_read", lambda path: None)
    monkeypatch.setattr(mg, "rss_mb", lambda: 123.0)
    assert mg.used_mb(fresh=True) == 123.0


# ── Cleaning up and refusing ─────────────────────────────────────────────────

def test_nothing_is_refused_or_cleaned_while_memory_is_fine(monkeypatch):
    _usage(monkeypatch, 150)
    called = []
    mg.on_pressure(lambda: called.append(1))
    assert mg.should_refuse() is False and called == []


def test_high_memory_triggers_cleanup_but_still_accepts_work(monkeypatch):
    _usage(monkeypatch, 400)
    called = []
    mg.on_pressure(lambda: called.append(1))
    assert mg.should_refuse() is False and called == [1]


def test_critical_memory_refuses_new_work(monkeypatch):
    _usage(monkeypatch, 480)
    assert mg.should_refuse() is True
    with pytest.raises(mg.MemoryPressure, match="busy"):
        mg.check_or_raise()


def test_cleanup_that_frees_enough_lets_work_through_again(monkeypatch):
    state = {"mb": 480}
    monkeypatch.setattr(mg, "used_mb", lambda fresh=False: state["mb"])
    monkeypatch.setattr(mg, "limit_mb", lambda: 512.0)
    mg.on_pressure(lambda: state.update(mb=250))
    assert mg.should_refuse() is False, "memory dropped below critical after the caches were emptied"


def test_a_failing_cleanup_never_breaks_the_caller(monkeypatch):
    _usage(monkeypatch, 480)

    def boom():
        raise RuntimeError("cleanup failed")

    mg.on_pressure(boom)
    assert mg.should_refuse() is True


def test_release_is_rate_limited_and_safe(monkeypatch):
    import gc
    runs = []
    monkeypatch.setattr(gc, "collect", lambda *a: runs.append(1) or 0)
    mg.release()
    mg.release()
    assert runs == [1]
    mg.release(force=True)
    assert runs == [1, 1]


def test_tuning_the_allocator_never_raises():
    mg.tune_allocator()


# ── Every entry point for heavy work honours it ──────────────────────────────

def test_audio_jobs_are_turned_away_at_critical(monkeypatch):
    monkeypatch.setattr(mg, "should_refuse", lambda: True)
    with pytest.raises(limits.Busy, match="busy"):
        limits.submit(lambda: None)


def test_long_recordings_are_turned_away_at_critical(monkeypatch):
    monkeypatch.setattr(mg, "should_refuse", lambda: True)
    with pytest.raises(tts_jobs.LongBusy, match="busy"):
        tts_jobs.submit_long(lambda: None)


def test_model_calls_are_turned_away_at_critical_without_using_a_slot(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(svc, "_gemini_client", lambda: SimpleNamespace(models=SimpleNamespace(
        generate_content=lambda **kw: SimpleNamespace(text="ok"), generate_content_stream=lambda **kw: iter([]))))
    monkeypatch.setattr(mg, "should_refuse", lambda: True)
    before = svc._LLM_SLOTS._value
    with pytest.raises(RuntimeError, match="busy"):
        svc._gemini_generate("x")
    assert svc._LLM_SLOTS._value == before


def test_work_goes_through_when_memory_is_fine(monkeypatch):
    monkeypatch.setattr(mg, "should_refuse", lambda: False)
    done = []
    limits.submit(lambda: done.append(1)).result(timeout=5)
    assert done == [1]


# ── Caps ─────────────────────────────────────────────────────────────────────

def test_writing_history_keeps_only_recent_sessions():
    for i in range(svc._WRITING_SESSIONS_MAX + 50):
        svc._writing_session_served(f"s-{uuid.uuid4().hex}-{i}")
    assert len(svc._writing_served_by_session) <= svc._WRITING_SESSIONS_MAX


def test_an_active_session_is_not_evicted_before_idle_ones():
    keep = "active-session"
    svc._writing_session_served(keep).append("fp")
    for i in range(svc._WRITING_SESSIONS_MAX - 5):
        svc._writing_session_served(f"idle-{uuid.uuid4().hex}-{i}")
        svc._writing_session_served(keep)
    assert "fp" in svc._writing_session_served(keep)


def test_pronunciation_guide_cache_is_small_and_emptied_under_pressure(monkeypatch):
    from routers import pronunciation_routes as pr
    assert pr._GUIDE_CACHE_MAX <= 150
    pr._guide_cache[("fr", "bonjour")] = (b"x", "audio/mpeg")
    monkeypatch.setattr(mg, "_clearers", [pr._clear_guide_cache])
    _usage(monkeypatch, 400)
    mg.should_refuse()
    assert len(pr._guide_cache) == 0


# ── Audio is streamed, not loaded ────────────────────────────────────────────

def _save(data: bytes) -> str:
    name = f"tts_fr-FR-male-1_{uuid.uuid4().hex[:8]}.mp3"
    audio_store.save(name, data, "audio/mpeg")
    return name


def test_ensure_local_returns_the_path_without_reading_the_file(app):
    name = _save(b"\xff\xfb\x90\x00" * 500)
    path, mime = audio_store.ensure_local(name)
    assert os.path.isfile(path) and mime == "audio/mpeg"


def test_a_lost_disk_copy_is_restored_from_the_database(app):
    data = bytes(range(256)) * 40
    name = _save(data)
    os.remove(audio_store._path(name))
    path, _ = audio_store.ensure_local(name)
    assert open(path, "rb").read() == data
    assert not os.path.exists(path + ".part"), "restored through a temporary file that is then renamed"


def test_unknown_audio_has_no_local_file(app):
    assert audio_store.ensure_local("tts_fr-FR-male-1_00000000.mp3") is None
    assert audio_store.ensure_local("../etc/passwd") is None


def test_audio_is_served_and_seekable(client):
    data = bytes(range(256)) * 400
    name = _save(data)
    full = client.get(f"/audio/{name}")
    assert full.status_code == 200 and full.content == data
    assert full.headers.get("accept-ranges") == "bytes"
    part = client.get(f"/audio/{name}", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == data[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(data)}"


def test_audio_still_plays_after_a_restart_wiped_the_disk(client):
    data = b"\xff\xfb\x90\x00" + bytes(300)
    name = _save(data)
    os.remove(audio_store._path(name))
    again = client.get(f"/audio/{name}")
    assert again.status_code == 200 and again.content == data


def test_download_header_is_still_set(client):
    name = _save(b"\xff\xfb\x90\x00" * 100)
    assert client.get(f"/audio/{name}?download=1").headers["content-disposition"] == f'attachment; filename="{name}"'


def test_version_reports_the_memory_limit_and_level(client):
    body = client.get("/api/version").json()
    assert body["memory_limit_mb"] > 0 and body["memory_level"] in ("ok", "high", "critical")
