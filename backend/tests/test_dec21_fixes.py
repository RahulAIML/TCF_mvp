"""Regression tests for the Dec 21 live QA fixes."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

import audio_mime
import gemini_service as gs
import listening_service as ls
import main
import reading_service as rs
import speaking_pregen as sp
import topic_bank


def test_opinion_topic_bank_has_large_combinatorial_space():
    topics = {topic_bank.speaking_topic("opinion") for _ in range(120)}
    assert len(topics) >= 50


def test_take_opening_regenerates_missing_pooled_audio(monkeypatch):
    pooled = {
        "reply": "Bonjour, que pensez-vous du télétravail ?",
        "audio_url": "/audio/missing_file.mp3",
        "session_topic": "Faut-il encourager le télétravail ?",
        "examiner_name": "Samuel Dupont",
        "examiner_role": None,
        "scenario_card": "Faut-il encourager le télétravail ?",
    }
    monkeypatch.setattr(sp.opening_pool, "take", lambda task_type: dict(pooled))
    monkeypatch.setattr(sp, "_topic_blocked", lambda *a, **k: False)
    monkeypatch.setattr(sp, "_remember_topic", lambda *a, **k: None)
    monkeypatch.setattr(sp.audio_store, "available", lambda url: False)
    monkeypatch.setattr(sp, "speaking_reply_audio", lambda text, sid, name=None: "/audio/regenerated.mp3")

    result = sp.take_opening("opinion", "practice", True, "sess-1")
    assert result["audio_url"] == "/audio/regenerated.mp3"


def test_take_opening_does_not_drop_audio_when_topics_blocked(monkeypatch):
    monkeypatch.setattr(sp.opening_pool, "take", lambda task_type: None)
    monkeypatch.setattr(sp, "_topic_blocked", lambda *a, **k: True)
    monkeypatch.setattr(sp, "_remember_topic", lambda *a, **k: None)
    monkeypatch.setattr(sp.content_bank, "recent_labels", lambda *a, **k: [])
    monkeypatch.setattr(
        sp,
        "generate_tcf_speaking_opening",
        lambda task_type, avoid=None: (_ for _ in ()).throw(RuntimeError("rate limited")),
    )
    monkeypatch.setattr(
        sp,
        "generate_tcf_speaking_reply",
        lambda **kwargs: {
            "reply": "Bonjour, je suis Samuel Dupont. Quel est votre avis ?",
            "audio_url": "/audio/tcf_audio_0_sess_12345678.mp3",
            "session_topic": kwargs["session_topic"],
            "examiner_name": "Samuel Dupont",
            "examiner_role": None,
            "scenario_card": kwargs["session_topic"],
        },
    )
    monkeypatch.setattr(sp.audio_store, "available", lambda url: True)

    result = sp.take_opening("opinion", "practice", True, "sess-2")
    assert result["audio_url"] == "/audio/tcf_audio_0_sess_12345678.mp3"


def test_take_opening_offline_fallback_still_synthesizes_audio(monkeypatch):
    monkeypatch.setattr(sp.opening_pool, "take", lambda task_type: None)
    monkeypatch.setattr(sp, "_topic_blocked", lambda *a, **k: False)
    monkeypatch.setattr(sp, "_remember_topic", lambda *a, **k: None)
    monkeypatch.setattr(sp.content_bank, "recent_labels", lambda *a, **k: [])
    monkeypatch.setattr(
        sp,
        "generate_tcf_speaking_reply",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("gemini down")),
    )
    monkeypatch.setattr(sp.audio_store, "available", lambda url: url == "/audio/offline_tts.mp3")
    monkeypatch.setattr(sp, "speaking_reply_audio", lambda text, sid, name=None: "/audio/offline_tts.mp3")

    result = sp.take_opening("opinion", "practice", True, "sess-3")
    assert result["audio_url"] == "/audio/offline_tts.mp3"


def test_transcribe_prompt_treats_language_as_hint(monkeypatch):
    seen_prompts = []

    class _FakeResp:
        text = "Bonjour madame."

    def fake_gen(contents, **kwargs):
        seen_prompts.append(contents[0])
        return _FakeResp()

    monkeypatch.setattr(gs, "has_speech", lambda data, mime: True)
    monkeypatch.setattr(gs, "_gemini_generate", fake_gen)

    out = gs.GeminiService.transcribe_bytes(b"RIFF" + b"\x00" * 100, language="pt", mime_type="audio/wav")
    assert out == "Bonjour madame."
    assert len(seen_prompts) == 1
    assert "another language" in seen_prompts[0].lower()


def test_transcribe_route_distinguishes_silence_vs_unrecognized_speech(monkeypatch):
    from database import Base, engine
    Base.metadata.create_all(bind=engine)
    client = TestClient(main.app)
    monkeypatch.setattr(gs.GeminiService, "transcribe_bytes", staticmethod(lambda data, lang, mime: ""))

    monkeypatch.setattr("routers.tcf_speaking_routes.has_speech", lambda data, mime: False)
    r_silent = client.post("/tcf/transcribe-audio", files={"audio": ("a.webm", b"\x1a\x45\xdf\xa3" * 20, "audio/webm")}, data={"language": "pt"})
    assert r_silent.status_code == 200
    assert r_silent.json()["no_speech"] is True
    assert r_silent.json()["message"] == audio_mime.NO_SPEECH_MESSAGE

    monkeypatch.setattr("routers.tcf_speaking_routes.has_speech", lambda data, mime: True)
    r_unrec = client.post("/tcf/transcribe-audio", files={"audio": ("a.webm", b"\x1a\x45\xdf\xa3" * 20, "audio/webm")}, data={"language": "pt"})
    assert r_unrec.status_code == 200
    assert r_unrec.json()["no_speech"] is True
    assert r_unrec.json()["message"] != audio_mime.NO_SPEECH_MESSAGE


def test_latency_and_pool_targets():
    assert rs.READING_TIME_BUDGET <= 20
    assert rs._READING_POOL.lazy_targets["C1"] >= 4
    assert rs._READING_POOL.lazy_targets["C2"] >= 4
    assert ls.QUESTION_DEADLINE_SECONDS <= 25
    assert ls.POOL_TARGET >= 4
