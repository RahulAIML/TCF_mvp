"""Speaking: Task 2 role-play opening is in character with a scenario card; pronunciation judged from the audio."""
import io
import json
import math
import struct
import wave

import pytest

import gemini_service
import tcf_ai_service as ai


def _wav(samples, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"".join(struct.pack("<h", int(s)) for s in samples))
    return buf.getvalue()


SPEECH = _wav([6000 * math.sin(2 * math.pi * 180 * t / 16000) for t in range(16000)])
SILENCE = _wav([0] * 16000)


class _Resp:
    def __init__(self, text):
        self.text = text


# ── Task 2 opening ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("opening", [
    "Bonjour, je m'appelle Sophie Martin. Vous venez vous renseigner pour vous inscrire ; quelles sont vos questions ?",
    "Bonjour ! Dans cette situation, je joue la réceptionniste. Posez-moi vos questions sur les tarifs.",
    "Bonjour, je suis votre examinatrice aujourd'hui.",
])
def test_narrating_openings_are_rejected(opening):
    assert not ai.role_play_opening_is_in_character(opening)


def test_in_character_greeting_is_accepted():
    assert ai.role_play_opening_is_in_character("Bonjour, bienvenue au centre d'escalade Vertical ! Qu'est-ce que je peux faire pour vous ?")


def test_role_play_opening_returns_card_role_and_in_character_line(monkeypatch):
    card = ("Vous voulez vous inscrire au centre d'escalade Vertical à Québec. Vous êtes à l'accueil. "
            "Posez des questions sur les horaires, les tarifs, le matériel et les cours pour débutants.")
    monkeypatch.setattr(ai, "_generate_json", lambda prompt, temperature=0.7: {
        "card": card,
        "role": "réceptionniste du centre d'escalade Vertical",
        "opening": "Bonjour, bienvenue au centre d'escalade Vertical ! Qu'est-ce que je peux faire pour vous ?",
    })
    monkeypatch.setattr(ai, "speaking_reply_audio", lambda text, sid, *a: "/audio/x.mp3")
    out = ai.generate_tcf_speaking_opening("role_play", [])
    assert out["scenario_card"] == card and out["session_topic"] == card
    assert out["examiner_role"] == "réceptionniste du centre d'escalade Vertical"
    assert out["reply"].startswith("Bonjour, bienvenue")


def test_role_play_opening_that_narrates_is_regenerated_not_served(monkeypatch):
    monkeypatch.setattr(ai, "_generate_json", lambda prompt, temperature=0.7: {
        "card": "Vous voulez louer un vélo pour la journée au comptoir d'un magasin. Posez des questions sur les prix et l'équipement.",
        "role": "vendeur",
        "opening": "Bonjour, je m'appelle Thomas. Vous venez louer un vélo, posez-moi vos questions.",
    })
    monkeypatch.setattr(ai, "speaking_reply_audio", lambda text, sid, *a: "/audio/x.mp3")
    with pytest.raises(RuntimeError):
        ai.generate_tcf_speaking_opening("role_play", [])


def test_role_play_prompt_puts_the_examiner_in_character_not_in_examiner_mode():
    card = ai.TCF_ROLE_PLAYS[0]["card"]
    prompt, topic, _name, role = ai._build_speaking_prompt(
        "Quels sont vos horaires ?", [], "role_play", "practice", False, None, card, None, None)
    assert topic == card and role == ai.TCF_ROLE_PLAYS[0]["role"]
    assert f"tu joues : {role}" in prompt
    assert "examinatrice TCF" not in prompt and "examinateur TCF" not in prompt


def test_topic_bank_role_play_topic_becomes_a_candidate_card_and_a_character():
    import topic_bank
    topic = topic_bank.speaking_topic("role_play")
    assert "L'examinateur joue" in topic                      # how topic_bank writes it
    card, role = ai.role_play_card_and_role(topic)
    assert "examinateur" not in card.lower() and "Vous parlez avec" in card
    assert role and role != ai._GENERIC_ROLE
    assert ai.scenario_card_for("role_play", topic) == card
    assert ai.scenario_card_for("basic_interaction", topic) is None


def test_curated_and_free_text_cards_keep_their_role():
    curated = ai.TCF_ROLE_PLAYS[2]
    assert ai.role_play_card_and_role(curated["card"]) == (curated["card"], curated["role"])
    free = "Vous voulez acheter un vélo d'occasion. Posez des questions sur le prix, l'état et la garantie."
    assert ai.role_play_card_and_role(free, "vendeur") == (free, "vendeur")
    assert ai.role_play_card_and_role(free)[1] == ai._GENERIC_ROLE


def test_fallback_start_with_a_narrating_reply_is_replaced_by_a_greeting(monkeypatch):
    import topic_bank
    monkeypatch.setattr(ai, "_generate_text", lambda prompt, temperature=0.4: "Bonjour, je m'appelle Claire. Vous venez vous inscrire.")
    monkeypatch.setattr(ai, "speaking_reply_audio", lambda text, sid, *a: None)
    out = ai.generate_tcf_speaking_reply("__START__", [], "role_play", session_topic=topic_bank.speaking_topic("role_play"))
    assert out["reply"] in ai.GENERIC_ROLE_GREETINGS
    assert out["scenario_card"] and "examinateur" not in out["scenario_card"].lower() and out["examiner_role"]


def test_stale_pooled_role_play_openings_are_discarded(monkeypatch):
    import speaking_pregen
    stale = {"reply": "Bonjour, je m'appelle Sophie. Vous venez vous inscrire à un cours.", "audio_url": "/audio/old.mp3",
             "session_topic": "Ancienne situation numéro un", "examiner_name": "Sophie Martin"}
    no_card = {"reply": "Bonjour, que puis-je faire pour vous ?", "audio_url": "/audio/old2.mp3",
               "session_topic": "Ancienne situation numéro deux", "examiner_name": "Sophie Martin"}
    fresh = {"reply": "Bonjour, bienvenue au centre ! Qu'est-ce que je peux faire pour vous ?", "audio_url": "/audio/new.mp3",
             "session_topic": "Vous voulez vous inscrire à un cours de yoga. Posez des questions sur les horaires et les tarifs.",
             "examiner_name": "Sophie Martin", "examiner_role": "réceptionniste", "scenario_card": "Vous voulez vous inscrire à un cours de yoga."}
    queue = iter([stale, no_card, fresh])
    monkeypatch.setattr(speaking_pregen.opening_pool, "take", lambda key: next(queue, None))
    served = speaking_pregen.take_opening("role_play", "practice", False, "stale-pool-session")
    assert served["audio_url"] == "/audio/new.mp3"


def test_offline_role_play_template_greets_in_character_with_a_card(monkeypatch):
    import speaking_pregen
    monkeypatch.setattr(speaking_pregen.opening_pool, "take", lambda key: None)

    def down(**kwargs):
        raise RuntimeError("model down")

    monkeypatch.setattr(speaking_pregen, "generate_tcf_speaking_reply", down)
    out = speaking_pregen.take_opening("role_play", "practice", False, "offline-session")
    assert out["reply"] in ai.GENERIC_ROLE_GREETINGS
    assert out["scenario_card"] and out["examiner_role"] and "examinateur" not in out["scenario_card"].lower()


def test_opinion_and_interview_keep_the_examiner_and_cards():
    prompt, topic, name, role = ai._build_speaking_prompt("__START__", [], "opinion", "practice", False, None, None)
    assert role is None and f"Tu es {name}" in prompt
    assert ai.scenario_card_for("opinion", topic) == topic
    assert ai.scenario_card_for("basic_interaction", "Parlez de vous") is None


def test_conversation_passes_the_role_through(client, monkeypatch):
    seen = {}

    def fake_reply(**kwargs):
        seen.update(kwargs)
        return {"reply": "Le cours coûte 20 $.", "audio_url": None, "session_topic": "card",
                "examiner_name": "Marie Dupont", "examiner_role": "réceptionniste", "scenario_card": "card"}

    monkeypatch.setattr("routers.tcf_speaking_routes.generate_tcf_speaking_reply", fake_reply)
    r = client.post("/tcf/conversation", json={
        "message": "Combien coûte le cours ?", "history": [{"role": "assistant", "content": "Bonjour !"}],
        "task_type": "role_play", "session_topic": "card", "examiner_role": "réceptionniste"})
    assert r.status_code == 200, r.text
    assert seen["examiner_role"] == "réceptionniste"
    assert r.json()["scenario_card"] == "card" and r.json()["examiner_role"] == "réceptionniste"


# ── Pronunciation from the recorded turns ───────────────────────────────────

def test_pronunciation_of_silent_turns_never_calls_the_model(client, monkeypatch):
    called = []
    monkeypatch.setattr(gemini_service, "_gemini_generate", lambda *a, **k: called.append(1))
    r = client.post("/tcf/speaking/pronunciation",
                    files=[("audio", ("t1.wav", SILENCE, "audio/wav")), ("audio", ("t2.wav", SILENCE, "audio/wav"))],
                    data={"transcripts": json.dumps(["", ""])})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["no_speech"] is True and body["turns_assessed"] == 0
    assert called == []


def test_pronunciation_is_judged_from_the_audio_and_invented_words_are_dropped(client, monkeypatch):
    seen = {}

    def fake_generate(contents, **kwargs):
        seen["parts"] = [c for c in contents if not isinstance(c, str)]
        seen["mimes"] = [p.inline_data.mime_type for p in seen["parts"]]
        return _Resp(json.dumps({
            "score": 14, "intelligibility": 7,
            "summary": "Prononciation claire avec un accent marqué.",
            "issues": [
                {"word": "inscrire", "problem": "le « in » nasal prononcé « inne »", "tip": "Gardez la bouche ouverte, sans fermer le n."},
                {"word": "grenouille", "problem": "invented", "tip": "invented"},
            ],
            "strengths": ["Bon rythme."],
        }))

    monkeypatch.setattr(gemini_service, "_gemini_generate", fake_generate)
    r = client.post("/tcf/speaking/pronunciation",
                    files=[("audio", ("t1.mp4", SPEECH, "audio/mp4;codecs=mp4a.40.2")),
                           ("audio", ("t2.wav", SILENCE, "audio/wav"))],
                    data={"transcripts": json.dumps(["Je voudrais m'inscrire au cours.", ""])})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["score"] == 10 and body["intelligibility"] == 7       # clamped to 0-10
    assert [i["word"] for i in body["issues"]] == ["inscrire"]       # word never said is dropped
    assert body["turns_assessed"] == 1                               # the silent turn is skipped
    assert len(seen["parts"]) == 1 and seen["mimes"] == ["audio/mp4"]  # Safari codec suffix stripped


def test_pronunciation_rejects_bad_transcripts(client):
    r = client.post("/tcf/speaking/pronunciation",
                    files=[("audio", ("t1.wav", SPEECH, "audio/wav"))], data={"transcripts": "not json"})
    assert r.status_code == 400
