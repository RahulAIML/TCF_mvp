"""The real backend with the paid speech provider replaced by a 3 s tone. Used only by the frontend e2e run
(frontend/playwright.download.config.ts): audio is stored, served and cached exactly like generated speech."""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import uvicorn  # noqa: E402

import tts_service  # noqa: E402


def _tone() -> bytes:
  with tempfile.TemporaryDirectory() as tmp:
    out = os.path.join(tmp, "tone.mp3")
    subprocess.run(
      ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=3",
       "-codec:a", "libmp3lame", "-b:a", "64k", out],
      check=True,
    )
    with open(out, "rb") as fh:
      return fh.read()


TONE = _tone()


def fake_synthesize(text, voice_id, *args, **kwargs):
  return {"data": TONE, "extension": "mp3", "mime_type": "audio/mpeg", "provider": "e2e"}


tts_service.synthesize = fake_synthesize

if __name__ == "__main__":
  import main

  uvicorn.run(main.app, host="127.0.0.1", port=int(os.getenv("PORT", "8011")), log_level="warning")
