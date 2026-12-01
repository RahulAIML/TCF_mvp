"""
TTS Service — voice registry, generation, and file persistence.

Provider chain: Gemini TTS first, ElevenLabs as the fallback; every file is an MP3.
Languages: French, English, Spanish, Portuguese (see LANGUAGES / VOICE_REGISTRY).
"""

import io
import logging
import os
import re
import threading
import time
import uuid
import wave
from typing import Callable, Optional, TypedDict

import requests
from dotenv import load_dotenv

import audio_clean

load_dotenv()

logger = logging.getLogger("tts_service")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

_ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY")
_ELEVENLABS_MODEL = os.getenv("ELEVENLABS_MODEL", "eleven_multilingual_v2")
_ELEVENLABS_OUTPUT_FORMAT = os.getenv("ELEVENLABS_OUTPUT_FORMAT", "mp3_22050_32")

_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
_GEMINI_TTS_MODEL = os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")

AUDIO_STORAGE_PATH = os.getenv("AUDIO_STORAGE_PATH", "data/audio")

MAX_TEXT_LENGTH = 10000  # characters accepted by the single-request helpers (used by other tools)
MAX_LONG_TEXT_LENGTH = 40000  # characters accepted by the text-to-speech page; voiced in pieces and joined
# One provider call never carries more than this many characters. A single call for thousands of
# characters is minutes of audio and exhausts the small server.
TTS_CHUNK_CHARS = max(400, int(os.getenv("TTS_CHUNK_CHARS", "1800")))

# ---------------------------------------------------------------------------
# Languages and voice registry
# ---------------------------------------------------------------------------
# Four languages are supported: French, English, Spanish and Portuguese.
# Both providers use multilingual voices (ElevenLabs eleven_multilingual_v2 and
# Gemini prebuilt voices speak the language of the text they are given), so each
# language gets the same four voices (2 male, 2 female). A voice id is
# "<locale>-<gender>-<n>", e.g. "es-ES-female-1". The French ids are unchanged.
# To add a voice: add a row to _BASE_VOICES (every language gets it) and, to
# add a language, a row to LANGUAGES. Set active=False to hide one.
# Each voice has its own env var so it never collides with the existing
# ELEVENLABS_VOICE_ID_FR used by the pronunciation/vocabulary modules.

class VoiceConfig(TypedDict):
    id: str
    label: str
    language: str
    gender: str
    active: bool
    elevenlabs_voice_id: str
    gemini_voice_name: str
    gemini_style: str
    pitch_semitones: float


# code -> (locale used in voice ids, name shown to people)
LANGUAGES: dict[str, tuple[str, str]] = {
    "fr": ("fr-FR", "French"),
    "en": ("en-US", "English"),
    "es": ("es-ES", "Spanish"),
    "pt": ("pt-BR", "Portuguese"),
}
DEFAULT_LANGUAGE = "fr"

# Pitch is never shifted. A ±4 semitone offset on four voices is what made one speaker sound
# like a child and the other like a very old person. Every voice is used at its natural pitch.
_ADULT_STYLE_FR = (
    "Speak in neutral standard French, the way a TCF Canada listening exam is recorded. "
    "You are a professional adult between 30 and 50 years old, in a quiet studio. "
    "Clear diction, natural pace, calm and even. No childlike voice, no elderly voice, "
    "no caricature, no strong regional accent."
)
# Adult Gemini prebuilt voices only. Left out on purpose: Leda (youthful), Fenrir (excitable),
# Algenib (gravelly), Gacrux (mature, reads as elderly), and Puck (the high voice that
# sounded like a child once it was pitched).
_FRENCH_ADULTS: list[tuple[str, str]] = [
    ("male", "Charon"),
    ("male", "Orus"),
    ("male", "Schedar"),
    ("male", "Achird"),
    ("male", "Algieba"),
    ("male", "Iapetus"),
    ("male", "Umbriel"),
    ("male", "Sadaltager"),
    ("female", "Kore"),
    ("female", "Aoede"),
    ("female", "Zephyr"),
    ("female", "Sulafat"),
    ("female", "Despina"),
    ("female", "Erinome"),
    ("female", "Vindemiatrix"),
    ("female", "Callirrhoe"),
]
# English, Spanish and Portuguese keep four adult voices and a real ElevenLabs id for fallback.
_OTHER_VOICES: list[tuple[str, int, str, str, str, str]] = [
    ("male", 1, "ELEVENLABS_VOICE_ID_TTS_M1", "2EiwWnXFnvU5JabPnv8n", "Charon",
     "Speak as a calm adult man, clear and professional, at a natural speed."),
    ("male", 2, "ELEVENLABS_VOICE_ID_TTS_M2", "SOYHLrjzK2X1ezoPC6cr", "Puck",
     "Speak as a clear adult man, warm and professional, at a natural speed."),
    ("female", 1, "ELEVENLABS_VOICE_ID_TTS_F1", "ThT5KcBeYPX3keUQqHPh", "Kore",
     "Speak as a calm adult woman, clear and professional, at a natural speed."),
    ("female", 2, "ELEVENLABS_VOICE_ID_TTS_F2", "XB0fDUnXU5powFXDhCwa", "Zephyr",
     "Speak as a clear adult woman, warm and professional, at a natural speed."),
]


def _voice(voice_id: str, label: str, language: str, gender: str, gemini_name: str, style: str, el_id: str) -> VoiceConfig:
    return {
        "id": voice_id,
        "label": label,
        "language": language,
        "gender": gender,
        "active": True,
        "elevenlabs_voice_id": el_id,
        "gemini_voice_name": gemini_name,
        "gemini_style": style,
        "pitch_semitones": 0.0,
    }


def _build_registry() -> dict[str, VoiceConfig]:
    registry: dict[str, VoiceConfig] = {}
    counts = {"male": 0, "female": 0}
    for gender, gemini_name in _FRENCH_ADULTS:
        counts[gender] += 1
        number = counts[gender]
        voice_id = f"fr-FR-{gender}-{number}"
        suffix = "" if number == 1 else f" {number}"
        registry[voice_id] = _voice(
            voice_id, f"French {gender.capitalize()}{suffix}", "fr", gender,
            gemini_name, _ADULT_STYLE_FR, "",
        )
    for code, (locale, language_name) in LANGUAGES.items():
        if code == "fr":
            continue
        for gender, number, env_var, el_default, gemini_name, style in _OTHER_VOICES:
            voice_id = f"{locale}-{gender}-{number}"
            suffix = "" if number == 1 else f" {number}"
            registry[voice_id] = _voice(
                voice_id, f"{language_name} {gender.capitalize()}{suffix}", code, gender,
                gemini_name, style, os.getenv(env_var, el_default),
            )
    return registry


VOICE_REGISTRY: dict[str, VoiceConfig] = _build_registry()


def normalize_language(language: str | None) -> str | None:
    """'fr', 'FR', 'fr-FR', 'French', 'français' ... -> 'fr'; None if it is not a supported language."""
    if not language or not str(language).strip():
        return None
    raw = str(language).strip().lower().replace("_", "-")
    if raw in LANGUAGES:
        return raw
    primary = raw.split("-")[0]
    if primary in LANGUAGES:
        return primary
    names = {
        "french": "fr", "francais": "fr", "français": "fr",
        "english": "en", "anglais": "en", "inglés": "en", "ingles": "en", "inglês": "en", "ingles": "en",
        "spanish": "es", "espanol": "es", "español": "es", "espagnol": "es", "espanhol": "es",
        "portuguese": "pt", "portugues": "pt", "português": "pt", "portugais": "pt",
    }
    return names.get(raw)


def list_languages() -> list[dict]:
    return [
        {"code": code, "locale": locale, "name": name, "voices": len(list_active_voices(code))}
        for code, (locale, name) in LANGUAGES.items()
        if list_active_voices(code)
    ]


def list_active_voices(language: str | None = None) -> list[dict]:
    wanted = normalize_language(language) if language else None
    if language and wanted is None:
        return []
    return [
        {"id": v["id"], "label": v["label"], "language": v["language"], "gender": v["gender"]}
        for v in VOICE_REGISTRY.values()
        if v["active"] and (wanted is None or v["language"] == wanted)
    ]


def get_voice(voice_id: str) -> VoiceConfig:
    voice = VOICE_REGISTRY.get(voice_id)
    if not voice or not voice["active"]:
        raise ValueError(f"Unknown or inactive voice: {voice_id!r}")
    return voice


def resolve_voice(language: str | None = None, voice_id: str | None = None, gender: str | None = None) -> VoiceConfig:
    """
    The voice to use for a request that names a language, a voice, or both.
    - voice only: that voice (its language is the voice's language);
    - language only: the first active voice of that language (the requested gender first, if given);
    - both: the voice, which must belong to that language.
    Raises ValueError with a message that says what IS available.
    """
    lang = normalize_language(language) if language else None
    if language and lang is None:
        supported = ", ".join(f"{c} ({n})" for c, (_l, n) in LANGUAGES.items())
        raise ValueError(f"Unsupported language {language!r}. Supported: {supported}.")

    if voice_id:
        voice = VOICE_REGISTRY.get(voice_id)
        if not voice or not voice["active"]:
            options = ", ".join(v["id"] for v in list_active_voices(lang))
            raise ValueError(f"Unknown voice {voice_id!r}. Available{' for ' + lang if lang else ''}: {options}.")
        if lang and voice["language"] != lang:
            options = ", ".join(v["id"] for v in list_active_voices(lang))
            raise ValueError(f"Voice {voice_id!r} is a {voice['language']} voice, not {lang}. Voices for {lang}: {options}.")
        return voice

    lang = lang or DEFAULT_LANGUAGE
    candidates = [v for v in VOICE_REGISTRY.values() if v["active"] and v["language"] == lang]
    if gender:
        g = str(gender).strip().lower()
        if g not in ("male", "female"):
            raise ValueError("gender must be 'male' or 'female'.")
        preferred = [v for v in candidates if v["gender"] == g]
        candidates = preferred or candidates
    if not candidates:
        raise ValueError(f"No voice is available for language {lang!r}.")
    return candidates[0]


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------

_SESSION = requests.Session()

GEMINI_SAMPLE_RATE = 24000  # Gemini TTS returns 16-bit mono PCM at 24 kHz

# ElevenLabs rejects requests above the plan's concurrency limit (HTTP 429), so every caller shares this cap.
ELEVENLABS_SLOTS = threading.BoundedSemaphore(max(1, int(os.getenv("ELEVENLABS_MAX_CONCURRENCY", "4"))))


def elevenlabs_post(url: str, headers: dict, payload: dict, timeout) -> requests.Response:
    """POST to ElevenLabs within the shared concurrency cap, retrying timeouts, 429s and 5xx."""
    import resilience

    def once() -> requests.Response:
        try:
            with ELEVENLABS_SLOTS:
                resp = _SESSION.post(url, headers=headers, json=payload, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as error:
            raise RuntimeError(f"ElevenLabs timeout: {error}") from error
        if resp.status_code == 429 or resp.status_code >= 500:
            raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:240]}")
        if resp.status_code >= 400:
            raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:240]}")
        return resp

    return resilience.retry(once, attempts=6, base=0.5, cap=8.0)


class AudioResult(TypedDict, total=False):
    data: bytes
    extension: str   # "mp3" (or "wav" only if no MP3 encoder is installed)
    mime_type: str
    provider: str
    provider_voice: str


def polish_mp3(mp3: bytes) -> bytes:
    """
    Decode an MP3, strip a full-scale noise burst at either end, fade, and encode again.
    The burst is in the provider's audio (and sometimes survives the first encode). Re-encoding
    after the PCM cleaner is what makes the file the learner hears end in silence.
    If ffmpeg is missing or fails, the original bytes are returned.
    """
    if not mp3 or not audio_clean.enabled():
        return mp3
    import shutil
    import subprocess
    import tempfile
    if shutil.which("ffmpeg") is None:
        return mp3
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "in.mp3")
            pcm_path = os.path.join(tmp, "in.pcm")
            out = os.path.join(tmp, "out.mp3")
            with open(src, "wb") as handle:
                handle.write(mp3)
            import limits
            decoded = limits.run_ffmpeg(
                ["ffmpeg", "-v", "error", "-i", src, "-f", "s16le", "-ac", "1", "-ar", str(GEMINI_SAMPLE_RATE), pcm_path],
                check=False, capture_output=True,
            )
            if decoded.returncode != 0 or not os.path.exists(pcm_path):
                return mp3
            with open(pcm_path, "rb") as handle:
                pcm = handle.read()
            cleaned, _report = audio_clean.clean_pcm(pcm, GEMINI_SAMPLE_RATE)
            with open(pcm_path, "wb") as handle:
                handle.write(cleaned)
            import limits
            encoded = limits.run_ffmpeg(
                ["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(GEMINI_SAMPLE_RATE), "-ac", "1",
                 "-i", pcm_path, "-codec:a", "libmp3lame", "-b:a", "64k", "-y", out],
                check=False, capture_output=True,
            )
            if encoded.returncode != 0 or not os.path.exists(out):
                return mp3
            with open(out, "rb") as handle:
                return handle.read() or mp3
    except Exception as exc:
        logger.warning("MP3 polish skipped: %s", exc)
        return mp3


def _pcm_to_mp3(pcm_bytes: bytes) -> bytes | None:
    """Encode Gemini's raw PCM as MP3 so every file the platform produces is a real MP3. None if no encoder."""
    try:
        import lameenc
    except ImportError:
        logger.warning("lameenc is not installed: Gemini audio will be saved as WAV, not MP3.")
        return None
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(64)
    encoder.set_in_sample_rate(GEMINI_SAMPLE_RATE)
    encoder.set_channels(1)
    encoder.set_quality(2)
    return bytes(encoder.encode(pcm_bytes)) + bytes(encoder.flush())


def _pcm_to_wav(pcm_bytes: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(GEMINI_SAMPLE_RATE)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def save_audio(result: AudioResult, voice_id: str, *, long_name: bool = False) -> tuple[str, str]:
    """
    Write the audio under AUDIO_STORAGE_PATH. Returns (file_name, url_path), url_path being "/audio/<file_name>".
    long_name=True uses a full 128-bit random name (files shared outside the app, e.g. through the MCP server).
    """
    import audio_store
    safe_id = voice_id.replace("/", "_")
    token = uuid.uuid4().hex if long_name else uuid.uuid4().hex[:8]
    file_name = f"tts_{safe_id}_{token}.{result['extension']}"
    mime = result.get("mime_type") or "audio/mpeg"
    url = audio_store.save(file_name, result["data"], mime)
    return file_name, url


def shift_pitch_pcm(pcm: bytes, semitones: float, sample_rate: int = GEMINI_SAMPLE_RATE) -> bytes:
    """Pitch shifting is disabled. The bytes are returned unchanged at the speaker's natural pitch."""
    return pcm


def _mp3_to_pcm(data: bytes, sample_rate: int = GEMINI_SAMPLE_RATE) -> bytes:
    import subprocess
    import limits
    proc = limits.run_ffmpeg(
        ["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", str(sample_rate), "pipe:1"],
        input=data, capture_output=True, timeout=30,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError("Could not decode MP3 for pitch shift.")
    return proc.stdout


def _with_pitch(data: bytes, extension: str, voice: VoiceConfig) -> tuple[bytes, str]:
    """Audio is stored at the provider's natural pitch and speed. Nothing is shifted."""
    return data, extension


def _generate_via_elevenlabs(text: str, voice: VoiceConfig, polish: bool = True) -> AudioResult:
    if not _ELEVENLABS_API_KEY:
        raise RuntimeError("ELEVENLABS_API_KEY not configured.")
    el_voice_id = voice["elevenlabs_voice_id"]
    if not el_voice_id:
        raise RuntimeError(f"No ElevenLabs voice ID configured for {voice['id']!r}.")

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{el_voice_id}"
    payload = {
        "text": text,
        "model_id": _ELEVENLABS_MODEL,
        "output_format": _ELEVENLABS_OUTPUT_FORMAT,
    }
    headers = {"xi-api-key": _ELEVENLABS_API_KEY, "Content-Type": "application/json"}
    logger.info("ElevenLabs TTS: voice=%s chars=%s", voice["id"], len(text))
    logger.info(
        "ElevenLabs TTS turn: registry=%s provider_voice=%s chars=%d",
        voice["id"], el_voice_id, len(text),
    )
    resp = elevenlabs_post(url, headers, payload, timeout=(5, 120))
    raw = resp.content
    data, _ext = _with_pitch(raw, "mp3", voice)
    if polish:
        data = polish_mp3(data)
    return {
        "data": data, "extension": "mp3", "mime_type": "audio/mpeg",
        "provider": "elevenlabs", "provider_voice": el_voice_id,
    }


def _clean_edges(pcm_bytes: bytes, voice_id: str) -> bytes:
    """
    Remove the loud noise burst Gemini can leave right after the last word, and the click at the start, then fade
    both ends (audio_clean.py). Never fails the generation: on any problem the original audio is used.
    """
    if not audio_clean.enabled():
        return pcm_bytes
    try:
        cleaned, report = audio_clean.clean_pcm(pcm_bytes, GEMINI_SAMPLE_RATE)
        if report.changed:
            logger.info(
                "Audio edges cleaned: voice=%s head -%.0f ms (burst %.0f ms), tail -%.0f ms (burst %.0f ms)",
                voice_id, report.trimmed_head_ms, report.burst_head_ms, report.trimmed_tail_ms, report.burst_tail_ms,
            )
        return cleaned
    except Exception as exc:
        logger.warning("Audio cleaning skipped (%s); using the original audio.", exc)
        return pcm_bytes


_GEMINI_TTS_TIMEOUT_MS = int(os.getenv("GEMINI_TTS_TIMEOUT_MS", "60000"))
_gemini_tts_client = None
_gemini_tts_client_lock = threading.Lock()


def _get_gemini_tts_client():
    """Shared client with a request timeout, so a stalled TTS call can never hang a job forever."""
    global _gemini_tts_client
    from google import genai as genai_client
    from google.genai import types
    with _gemini_tts_client_lock:
        if _gemini_tts_client is None or _gemini_tts_client[0] is not genai_client:
            kwargs = {"api_key": _GEMINI_API_KEY}
            http_options_cls = getattr(types, "HttpOptions", None)
            if http_options_cls is not None:
                kwargs["http_options"] = http_options_cls(timeout=_GEMINI_TTS_TIMEOUT_MS, api_version="v1beta")
            _gemini_tts_client = (genai_client, genai_client.Client(**kwargs))
        return _gemini_tts_client[1]


def _pcm_from_audio_bytes(raw: bytes) -> bytes:
    """Gemini 3.8 returns a WAV for unary calls and headerless PCM when we ask for audio/l16."""
    if raw[:4] == b"RIFF":
        import wave as _wave
        with _wave.open(io.BytesIO(raw), "rb") as wf:
            return wf.readframes(wf.getnframes())
    return raw


def _interaction_pcm(voice: VoiceConfig, text: str) -> bytes:
    """Gemini 3.8 TTS speaks with the voice named in speech_config.

    google-genai 1.x sent the retired Interactions schema, which the API rejects. The SDK 2+
    request puts the voice in generation_config.speech_config and asks for audio via response_format.
    There is no fallback that omits the voice: a failure is raised so another real voice can be used.
    """
    client = _get_gemini_tts_client()
    provider_voice = voice["gemini_voice_name"]
    style = voice.get("gemini_style") or ""
    content: dict = {"type": "text", "text": text}
    if style:
        content["annotations"] = [{"type": "speech_metadata", "style": style}]
    logger.info(
        "Gemini TTS turn: registry=%s provider_voice=%s style=%s chars=%d",
        voice["id"], provider_voice, style, len(text),
    )
    interaction = client.interactions.create(
        model=_GEMINI_TTS_MODEL,
        input=[{"type": "user_input", "content": [content]}],
        response_format={"type": "audio"},
        generation_config={"speech_config": [{"voice": provider_voice}]},
    )
    return _pcm_from_audio_bytes(_audio_bytes_from_interaction(interaction, provider_voice))


def _audio_bytes_from_interaction(interaction, provider_voice: str) -> bytes:
    import base64
    audio = getattr(interaction, "output_audio", None)
    data = getattr(audio, "data", None) if audio is not None else None
    if data is None and isinstance(audio, dict):
        data = audio.get("data")
    if isinstance(data, str):
        data = base64.b64decode(data)
    if data:
        return bytes(data)
    for step in getattr(interaction, "steps", None) or []:
        for block in getattr(step, "content", None) or []:
            raw = getattr(block, "data", None)
            if isinstance(raw, str):
                raw = base64.b64decode(raw)
            if raw:
                return bytes(raw)
    raise RuntimeError(f"Gemini TTS returned no audio for voice {provider_voice}")


def _generate_via_gemini(text: str, voice: VoiceConfig, polish: bool = True) -> AudioResult:
    if not _GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY not configured.")
    try:
        pcm_bytes = _interaction_pcm(voice, text)
    except Exception as error:
        logger.exception(
            "Gemini TTS failed for registry=%s provider_voice=%s: %s",
            voice["id"], voice["gemini_voice_name"], error,
        )
        raise
    pcm_bytes = _clean_edges(pcm_bytes, voice["id"])
    mp3 = _pcm_to_mp3(pcm_bytes)
    provider_voice = voice["gemini_voice_name"]
    if mp3:
        data = polish_mp3(mp3) if polish else mp3
        return {"data": data, "extension": "mp3", "mime_type": "audio/mpeg", "provider": "gemini", "provider_voice": provider_voice}
    return {"data": _pcm_to_wav(pcm_bytes), "extension": "wav", "mime_type": "audio/wav", "provider": "gemini", "provider_voice": provider_voice}


def synthesize_elevenlabs(text: str, voice_id: str, polish: bool = True) -> AudioResult:
    """
    Generate audio via ElevenLabs only — no Gemini fallback.
    Use for cases where a real human-sounding distinct voice is required (e.g. dialogue TTS).
    """
    text = text.strip()
    if not text:
        raise ValueError("Text must not be empty.")
    if len(text) > MAX_TEXT_LENGTH:
        raise ValueError(f"Text exceeds maximum length of {MAX_TEXT_LENGTH} characters.")
    return _generate_via_elevenlabs(text, get_voice(voice_id), polish=polish)


def synthesize_gemini(text: str, voice_id: str, polish: bool = True) -> AudioResult:
    """Generate audio via Gemini only (no ElevenLabs fallback) with the voice's Gemini counterpart."""
    text = text.strip()
    if not text:
        raise ValueError("Text must not be empty.")
    if len(text) > MAX_TEXT_LENGTH:
        raise ValueError(f"Text exceeds maximum length of {MAX_TEXT_LENGTH} characters.")
    return _generate_via_gemini(text, get_voice(voice_id), polish=polish)


def synthesize(text: str, voice_id: str) -> AudioResult:
    """
    Generate the audio for `text` with the requested voice and return it (nothing is written to disk).
    Raises ValueError for bad input, RuntimeError for provider failure.
    """
    text = text.strip()
    if not text:
        raise ValueError("Text must not be empty.")
    if len(text) > MAX_TEXT_LENGTH:
        raise ValueError(f"Text exceeds maximum length of {MAX_TEXT_LENGTH} characters.")

    voice = get_voice(voice_id)
    if len(text) > TTS_CHUNK_CHARS:
        return synthesize_long(text, voice_id)

    try:
        return _generate_via_gemini(text, voice)
    except Exception as gemini_err:
        logger.warning("Gemini TTS failed (%s), falling back to ElevenLabs.", gemini_err)
        try:
            return _generate_via_elevenlabs(text, voice)
        except Exception as el_err:
            raise RuntimeError(f"Audio generation failed (Gemini: {gemini_err}; ElevenLabs: {el_err})") from el_err


_CUT_MARKS = ((". ", 1), ("! ", 1), ("? ", 1), ("… ", 1), ("; ", 1), (": ", 1), (", ", 1), (" ", 0))
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def _cut_point(sentence: str, limit: int) -> int:
    """Index to cut an over-long sentence: the latest punctuation or space inside the limit."""
    best = -1
    for mark, keep in _CUT_MARKS:
        i = sentence.rfind(mark, 0, limit)
        if i != -1:
            best = max(best, i + keep)
    return best if best >= limit * 0.4 else limit


def split_for_speech(text: str, limit: int | None = None) -> list[str]:
    """Cut text into pieces of at most `limit` characters, at sentence ends where possible."""
    limit = limit or TTS_CHUNK_CHARS
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for paragraph in re.split(r"\n\s*\n", text):
        for sentence in _SENTENCE_END.split(paragraph.strip()):
            sentence = sentence.strip()
            while len(sentence) > limit:
                cut = _cut_point(sentence, limit)
                flush()
                chunks.append(sentence[:cut].strip())
                sentence = sentence[cut:].strip()
            if not sentence:
                continue
            if current and len(current) + 1 + len(sentence) > limit:
                flush()
            current = f"{current} {sentence}".strip()
    flush()
    return chunks


def _synthesize_piece(text: str, voice: VoiceConfig, provider: str) -> AudioResult:
    """One piece with one provider, tried twice: a single provider blip must not fail a long recording."""
    last: Exception | None = None
    for attempt in range(2):
        try:
            if provider == "gemini":
                return _generate_via_gemini(text, voice)
            return _generate_via_elevenlabs(text, voice)
        except Exception as error:  # noqa: BLE001 - retried, then reported by the caller
            last = error
            logger.warning("%s piece failed (attempt %d): %s", provider, attempt + 1, error)
            time.sleep(1.5)
    raise RuntimeError(f"{provider} failed: {last}")


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def synthesize_long_to_file(
    text: str,
    voice_id: str,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> tuple[str, str]:
    """
    Voice text of any allowed length one piece at a time, appending each MP3 piece to a file as soon as it is
    made, so memory holds one piece and never the whole recording. Returns (path of the finished MP3, provider).
    The whole recording uses one provider (pieces from two providers differ in sample rate), so if a piece cannot
    be made, the recording restarts on the other one. A failed recording leaves no file behind.
    """
    import audio_store
    from listening_service import strip_mp3_metadata

    text = text.strip()
    if not text:
        raise ValueError("Text must not be empty.")
    if len(text) > MAX_LONG_TEXT_LENGTH:
        raise ValueError(f"Text exceeds maximum length of {MAX_LONG_TEXT_LENGTH} characters.")
    voice = get_voice(voice_id)
    pieces = split_for_speech(text)
    path = os.path.join(audio_store._dir(), f".long_{uuid.uuid4().hex}.part")

    providers = ["gemini"] + (["elevenlabs"] if _ELEVENLABS_API_KEY else [])
    failure: Exception | None = None
    try:
        for provider in providers:
            done = 0
            try:
                with open(path, "wb") as out:  # reopening truncates: a retry on the other provider starts clean
                    for index, piece in enumerate(pieces):
                        if on_progress:
                            on_progress(index, len(pieces))
                        result = _synthesize_piece(piece, voice, provider)
                        if result["extension"] != "mp3":
                            raise RuntimeError("The MP3 encoder is not available for long audio.")
                        out.write(strip_mp3_metadata(result["data"]))
                        del result
                        done += 1
                if on_progress:
                    on_progress(len(pieces), len(pieces))
                return path, provider
            except Exception as error:  # noqa: BLE001 - try the next provider from the start
                failure = error
                logger.warning("Long audio with %s failed after %d of %d pieces: %s", provider, done, len(pieces), error)
        raise RuntimeError(f"Audio generation failed: {failure}")
    except BaseException:
        _remove_quietly(path)
        raise


def synthesize_long(
    text: str,
    voice_id: str,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> AudioResult:
    """The same recording as bytes, for callers limited to a few thousand characters (the file is removed)."""
    path, provider = synthesize_long_to_file(text, voice_id, on_progress)
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    finally:
        _remove_quietly(path)
    voice = get_voice(voice_id)
    return {
        "data": data,
        "extension": "mp3",
        "mime_type": "audio/mpeg",
        "provider": provider,
        "provider_voice": voice["gemini_voice_name"] if provider == "gemini" else voice["elevenlabs_voice_id"],
    }


def save_audio_file(path: str, voice_id: str) -> str:
    """Store a finished recording that is already on disk. Returns its URL path."""
    import audio_store

    safe_id = voice_id.replace("/", "_")
    return audio_store.save_file(f"tts_{safe_id}_{uuid.uuid4().hex[:8]}.mp3", path, "audio/mpeg")


def generate_tts_audio(text: str, voice_id: str, on_progress: Optional[Callable[[int, int], None]] = None) -> str:
    """
    Generate TTS audio for `text` using the requested voice.
    Returns the audio URL (e.g. /audio/tts_fr-FR-male-1_abc123.mp3).
    Raises ValueError for bad input, RuntimeError for provider failure.
    """
    if len(text.strip()) > TTS_CHUNK_CHARS:
        path, _provider = synthesize_long_to_file(text, voice_id, on_progress)
        return save_audio_file(path, voice_id)
    result = synthesize(text, voice_id)
    if on_progress:
        on_progress(1, 1)
    return save_audio(result, voice_id)[1]
