"""The examiner's voice follows the examiner's name: a male name never speaks with the female voice."""
import pytest

import tcf_ai_service as ai
import topic_bank
import tts_service


def test_every_listed_examiner_has_the_matching_gender():
  for name, title in topic_bank.EXAMINERS:
    assert topic_bank.examiner_gender(name) == ("male" if title == "examinateur" else "female")
  assert topic_bank.examiner_gender("Jean-Pierre Bernard") == "male"
  assert topic_bank.examiner_gender("Luc Bouchard") == "male"
  assert topic_bank.examiner_gender("Marie Dupont") == "female"
  assert topic_bank.examiner_gender(None) == "female" and topic_bank.examiner_gender("Inconnu") == "female"


def test_voice_choice_uses_the_gendered_env_ids(monkeypatch):
  monkeypatch.setattr(ai, "ELEVENLABS_VOICE_ID", "single")
  monkeypatch.setattr(ai, "ELEVENLABS_VOICE_ID_MALE", "male-id")
  monkeypatch.setattr(ai, "ELEVENLABS_VOICE_ID_FEMALE", "female-id")
  assert ai.examiner_voice("male") == ("male-id", "fr-FR-male-1")
  assert ai.examiner_voice("female") == ("female-id", "fr-FR-female-1")


def test_female_falls_back_to_the_single_voice_and_male_never_uses_it(monkeypatch):
  monkeypatch.setattr(ai, "ELEVENLABS_VOICE_ID", "single")
  monkeypatch.setattr(ai, "ELEVENLABS_VOICE_ID_MALE", None)
  monkeypatch.setattr(ai, "ELEVENLABS_VOICE_ID_FEMALE", None)
  assert ai.examiner_voice("female")[0] == "single"
  assert ai.examiner_voice("male") == (None, "fr-FR-male-1")


@pytest.mark.parametrize("name,expected_voice,expected_gemini", [
  ("Jean-Pierre Bernard", "male-id", "fr-FR-male-1"),
  ("Luc Bouchard", "male-id", "fr-FR-male-1"),
  ("Marie Dupont", "female-id", "fr-FR-female-1"),
])
def test_speaking_audio_requests_the_voice_for_the_examiner(monkeypatch, tmp_path, name, expected_voice, expected_gemini):
  monkeypatch.setattr(ai, "AUDIO_STORAGE_PATH", str(tmp_path))
  monkeypatch.setattr(ai, "ELEVENLABS_API_KEY", "key")
  monkeypatch.setattr(ai, "ELEVENLABS_VOICE_ID_MALE", "male-id")
  monkeypatch.setattr(ai, "ELEVENLABS_VOICE_ID_FEMALE", "female-id")
  urls = []

  class Response:
    content = b"\xff\xfb\x90\x00" * 100

  monkeypatch.setattr(tts_service, "elevenlabs_post", lambda url, *a, **k: urls.append(url) or Response())
  monkeypatch.setattr(tts_service, "polish_mp3", lambda data: data)
  assert ai.speaking_reply_audio("Bonjour.", "sess", name)
  assert urls and urls[0].endswith(f"/{expected_voice}")


def test_a_male_examiner_falls_back_to_the_male_gemini_voice(monkeypatch, tmp_path):
  monkeypatch.setattr(ai, "AUDIO_STORAGE_PATH", str(tmp_path))
  monkeypatch.setattr(ai, "ELEVENLABS_API_KEY", None)
  used = []

  def fake_gemini(text, voice_id, polish=True):
    used.append(voice_id)
    return {"data": b"\xff\xfb\x90\x00" * 100, "extension": "mp3", "mime_type": "audio/mpeg"}

  monkeypatch.setattr(tts_service, "synthesize_gemini", fake_gemini)
  ai.speaking_reply_audio("Bonjour.", "s", "Luc Bouchard")
  ai.speaking_reply_audio("Bonjour.", "s", "Marie Dupont")
  assert used == ["fr-FR-male-1", "fr-FR-female-1"]


def test_the_opening_audio_uses_the_chosen_examiner(monkeypatch):
  seen = []
  monkeypatch.setattr(ai, "speaking_reply_audio", lambda text, sid, name=None: seen.append(name) or "/audio/x.mp3")
  monkeypatch.setattr(ai, "_pick_examiner", lambda sid: ("Luc Bouchard", "examinateur"))
  monkeypatch.setattr(ai, "_generate_json", lambda *a, **k: {"topic": "Les transports en commun à Montréal", "opening": "Bonjour, je m'appelle Luc Bouchard, je suis votre examinateur aujourd'hui. Aimez-vous voyager ?"})
  out = ai.generate_tcf_speaking_opening("basic_interaction")
  assert seen == ["Luc Bouchard"] and out["examiner_name"] == "Luc Bouchard"
