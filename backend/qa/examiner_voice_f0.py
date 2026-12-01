"""Live check: a male-named examiner speaks with a male voice (median F0 under 160 Hz). Not part of CI.

    python qa/examiner_voice_f0.py [BASE_URL]      # needs ffmpeg and librosa

Asks for session openings (one at a time) until a male examiner comes up, downloads the opening clip and measures
its fundamental frequency with librosa.pyin. Also measures one female examiner for comparison.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import urllib.request

import numpy as np

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import topic_bank  # noqa: E402

BASE = (sys.argv[1] if len(sys.argv) > 1 else "https://tcf-mvp.onrender.com").rstrip("/")


def post(path: str, payload: dict) -> dict:
  req = urllib.request.Request(f"{BASE}{path}", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
  with urllib.request.urlopen(req, timeout=150) as resp:
    return json.loads(resp.read())


def median_f0(url: str) -> float:
  import librosa

  with urllib.request.urlopen(url if url.startswith("http") else f"{BASE}{url}", timeout=60) as resp, \
      tempfile.NamedTemporaryFile(suffix=".mp3") as src, tempfile.NamedTemporaryFile(suffix=".wav") as wav:
    src.write(resp.read())
    src.flush()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src.name, "-ac", "1", "-ar", "22050", wav.name], check=True)
    samples, rate = librosa.load(wav.name, sr=22050)
  f0, voiced, _ = librosa.pyin(samples, fmin=65, fmax=400, sr=rate)
  return float(np.nanmedian(f0[voiced])) if np.any(voiced) else float("nan")


def main() -> int:
  seen: dict[str, float] = {}
  for _ in range(20):
    data = post("/tcf/speaking/opening", {"task_type": "basic_interaction"})
    gender = topic_bank.examiner_gender(data.get("examiner_name"))
    if gender in seen or not data.get("audio_url"):
      continue
    seen[gender] = median_f0(data["audio_url"])
    print(f"{gender:6} examiner {data.get('examiner_name')!r}: median F0 = {seen[gender]:.0f} Hz", flush=True)
    if len(seen) == 2:
      break
  male = seen.get("male")
  ok = male is not None and male < 160
  print("PASS" if ok else "FAIL", f"male examiner median F0 {male} Hz (needs < 160)")
  return 0 if ok else 1


if __name__ == "__main__":
  raise SystemExit(main())
