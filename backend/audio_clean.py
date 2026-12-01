"""
audio_clean.py — clean the edges of generated speech before it is encoded as MP3.

Why: the encoder is not the cause (a clean tone encodes with no burst at either end). The voice provider's raw
audio can carry a short loud burst of noise right after the last word, and a click/pop at the very start. That
ends up in every MP3 made from it. This module removes it from the raw 16-bit mono PCM, then fades the start
and end so nothing is cut abruptly.

What it does (all on the raw PCM, only the first and last ~half second are analysed):
  1. Removes DC offset.
  2. Finds how loud the speech normally is (90th percentile of the 10 ms frame levels).
  3. At the END, and at the START, drops a short run (up to 400 ms) of frames that are all of:
       - loud (well above a typical fricative: at least TAIL_LOUD_FRACTION of the speech level),
       - noise-like (flat spectrum), and
       - not voiced (no pitch: no periodicity in the 60-400 Hz range).
     Speech is voiced or, for fricatives such as "s" and "ch", quieter than vowels, so real words are kept; a burst of
     broadband noise is loud, flat and has no pitch.
  4. Replaces the silence at both ends with a short pad of true silence, and applies a 12 ms fade-in and a 60 ms
     fade-out to the speech itself.

It never raises into the caller's path: clean_pcm() returns the input unchanged when the audio has no clear
speech, is too short, or anything goes wrong. Turn it off with TTS_CLEAN_AUDIO=0.
"""

import logging
import os
from dataclasses import dataclass

import numpy as np

logger = logging.getLogger("audio_clean")

FRAME_MS = 10
MAX_EDGE_MS = 400            # the longest burst that is treated as an artifact
MIN_BURST_MS = 30            # shorter than this is a click: handled by the fades
TAIL_LOUD_FRACTION = 0.28    # a burst frame must be at least this fraction of the speech level
FLATNESS_MIN = 0.25          # spectral flatness (0 = a pure tone, 1 = white noise)
VOICED_MAX = 0.65            # normalised autocorrelation peak; above this the frame has a pitch
SILENCE_FRACTION = 0.03      # below this fraction of the speech level a frame counts as silence
KEEP_PAD_MS = 100            # silence kept before the first and after the last sound
FADE_IN_MS = 12
FADE_OUT_MS = 60
MIN_SPEECH_MS = 150
TRANSITION_FRAMES = 3        # quiet-but-not-silent frames tolerated between the silence and a burst (codec ramps)
QUIET_FRACTION = 0.08        # below this a frame is quiet: silence or the hiss floor Gemini leaves after speech
ISOLATED_MAX_MS = 200        # an edge event this short, after a pause, cannot be a word
ISOLATION_GAP_MS = 120       # minimum quiet gap separating an edge event from the speech
MAX_EDGE_EVENTS = 3          # burst + breath + click: remove up to this many isolated events per edge
KEEP_DECAY_MS = 80           # quiet frames kept after the last word (natural decay) before the fade
KEEP_ONSET_MS = 30           # quiet frames kept before the first word (breath-in onset) before the fade-in


@dataclass
class CleanReport:
  trimmed_head_ms: float = 0.0
  trimmed_tail_ms: float = 0.0
  burst_head_ms: float = 0.0
  burst_tail_ms: float = 0.0
  changed: bool = False


def enabled() -> bool:
  return os.getenv("TTS_CLEAN_AUDIO", "1").strip().lower() not in ("0", "false", "no", "off")


def _frame_rms(x: np.ndarray, frame: int) -> np.ndarray:
  n = len(x) // frame
  if n == 0:
    return np.zeros(0)
  blocks = x[: n * frame].reshape(n, frame)
  return np.sqrt(np.mean(blocks ** 2, axis=1))


def _window(x: np.ndarray, centre: int, length: int) -> np.ndarray:
  lo = max(0, centre - length // 2)
  hi = min(len(x), lo + length)
  lo = max(0, hi - length)
  return x[lo:hi]


def _flatness(win: np.ndarray, rate: int) -> float:
  """Spectral flatness in the speech band (200 Hz - 8 kHz): geometric / arithmetic mean of the power spectrum."""
  if len(win) < 64:
    return 0.0
  spec = np.abs(np.fft.rfft(win * np.hanning(len(win)))) ** 2
  freqs = np.fft.rfftfreq(len(win), 1.0 / rate)
  band = spec[(freqs >= 200) & (freqs <= min(8000, rate / 2 - 1))]
  band = band[band > 0]
  if len(band) < 4:
    return 0.0
  return float(np.exp(np.mean(np.log(band))) / np.mean(band))


def _voicing(win: np.ndarray, rate: int) -> float:
  """Normalised autocorrelation peak for pitch lags 60-400 Hz: high for voiced speech, low for noise."""
  if len(win) < int(rate / 60) * 2:
    return 0.0
  w = win - np.mean(win)
  energy = float(np.dot(w, w))
  if energy <= 0:
    return 0.0
  n = 1 << (2 * len(w) - 1).bit_length()
  f = np.fft.rfft(w, n)
  ac = np.fft.irfft(f * np.conj(f), n)[: len(w)]
  lo, hi = int(rate / 400), int(rate / 60)
  return float(np.max(ac[lo:hi]) / ac[0])


def _is_burst_frame(x: np.ndarray, i: int, frame: int, rms: np.ndarray, ref: float, rate: int) -> bool:
  block = x[i * frame:(i + 1) * frame]
  # A full-scale burst (the click at the end of some TTS MP3s) sits on the rails.
  # Ordinary speech, even when loud, only touches the rail at the peaks of a vowel.
  if len(block) and float(np.mean(np.abs(block) >= 30000)) >= 0.08:
    return True
  if rms[i] < TAIL_LOUD_FRACTION * ref:
    return False
  win = _window(x, i * frame + frame // 2, int(rate * 0.040))
  return _voicing(win, rate) < VOICED_MAX and _flatness(win, rate) > FLATNESS_MIN


BURST_MIN_LEVEL = 0.4        # an isolated event must reach this fraction of the speech level to count as a burst
BURST_NOISY_SHARE = 0.7      # and this share of its frames must be noise (flat spectrum, no pitch) or on the rails


def _region_is_burst(x: np.ndarray, rms: np.ndarray, lo: int, hi: int, frame: int, rate: int, ref: float) -> bool:
  """
  True when the frames [lo, hi) are a burst: loud, and noise-like in most frames. Every frame is judged on its own
  40 ms window, so a short real word (a pitched syllable, however its formants move) is never mistaken for noise.
  """
  if hi <= lo or float(np.max(rms[lo:hi])) < BURST_MIN_LEVEL * ref:
    return False
  noisy = 0
  for i in range(lo, hi):
    if _is_burst_frame(x, i, frame, rms, ref, rate):
      noisy += 1
  return noisy >= BURST_NOISY_SHARE * (hi - lo)


def _drop_isolated_edge_events(x: np.ndarray, rms: np.ndarray, start: int, end: int, frame: int, rate: int,
                               ref: float, from_end: bool) -> tuple[int, float]:
  """
  Remove short, unvoiced events that sit alone at an edge after a pause (Gemini's end-of-speech noise burst,
  a breath, a click). Returns the new edge (frame index) and the total duration removed in ms.
  """
  quiet = QUIET_FRACTION * ref
  max_len = ISOLATED_MAX_MS // FRAME_MS
  min_gap = ISOLATION_GAP_MS // FRAME_MS
  removed_ms = 0.0
  for _ in range(MAX_EDGE_EVENTS):
    if from_end:
      e = end
      while e > start and rms[e - 1] < quiet:
        e -= 1
      s_ = e
      while s_ > start and rms[s_ - 1] >= quiet:
        s_ -= 1
      g = s_
      while g > start and rms[g - 1] < quiet:
        g -= 1
      event, gap = e - s_, s_ - g
      if not (0 < event <= max_len and gap >= min_gap and g > start):
        break
      if not _region_is_burst(x, rms, s_, e, frame, rate, ref):
        break
      end = s_
      removed_ms += event * FRAME_MS
    else:
      s_ = start
      while s_ < end and rms[s_] < quiet:
        s_ += 1
      e = s_
      while e < end and rms[e] >= quiet:
        e += 1
      g = e
      while g < end and rms[g] < quiet:
        g += 1
      event, gap = e - s_, g - e
      if not (0 < event <= max_len and gap >= min_gap and g < end):
        break
      if not _region_is_burst(x, rms, s_, e, frame, rate, ref):
        break
      start = e
      removed_ms += event * FRAME_MS
  return (end if from_end else start), removed_ms


class _Signal:
  """
  The samples with the DC offset removed, as float64, produced one slice at a time from the original 16-bit data.
  A two-minute piece as one float64 array is 23 MB and the old code made about five of them (115 MB per piece,
  measured); every use here is a slice, so only the slice being looked at is ever converted.
  """

  def __init__(self, raw: np.ndarray) -> None:
    self.raw = raw
    self.mean = float(np.mean(raw, dtype=np.float64))

  def __len__(self) -> int:
    return len(self.raw)

  def __getitem__(self, s: slice) -> np.ndarray:
    return self.raw[s].astype(np.float64) - self.mean


_CHUNK_FRAMES = 500  # 5 s of 10 ms frames per step when a pass covers the whole piece


def _signal_rms(x: _Signal, frame: int) -> np.ndarray:
  n = len(x) // frame
  if n == 0:
    return np.zeros(0)
  parts = []
  for a in range(0, n, _CHUNK_FRAMES):
    b = min(n, a + _CHUNK_FRAMES)
    blocks = x[a * frame: b * frame].reshape(b - a, frame)
    parts.append(np.sqrt(np.mean(blocks ** 2, axis=1)))
  return np.concatenate(parts)


def _render(x: _Signal, start: int, end: int, fi: int, fo: int, pad: int) -> bytes:
  """The samples [start, end) faded in over `fi` and out over `fo`, with `pad` zeros each side, as 16-bit PCM."""
  out = bytearray(np.zeros(pad, dtype="<i2").tobytes())
  length = end - start
  step = _CHUNK_FRAMES * 240
  for a in range(0, length, step):
    b = min(length, a + step)
    seg = x[start + a: start + b]
    if fi > 0 and a < fi:
      k = min(b, fi)
      seg[: k - a] *= (0.5 - 0.5 * np.cos(np.linspace(0, np.pi, fi)))[a:k]
    if fo > 0 and b > length - fo:
      k = max(a, length - fo)
      ramp = 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, fo))
      seg[k - a:] *= ramp[k - (length - fo): b - (length - fo)]
    out += np.clip(np.round(seg), -32768, 32767).astype("<i2").tobytes()
  out += np.zeros(pad, dtype="<i2").tobytes()
  return bytes(out)


def _speech_level(rms: np.ndarray) -> float:
  if len(rms) == 0:
    return 0.0
  loud = rms[rms > 0.02 * rms.max()]
  return float(np.percentile(loud, 90)) if len(loud) else 0.0


def clean_pcm(pcm: bytes, rate: int = 24000) -> tuple[bytes, CleanReport]:
  """Clean raw 16-bit little-endian mono PCM. Returns (pcm, report); the input itself if nothing needed doing."""
  report = CleanReport()
  try:
    if len(pcm) < 2 * rate * MIN_SPEECH_MS // 1000:
      return pcm, report
    raw = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2")
    x = _Signal(raw)
    frame = rate * FRAME_MS // 1000
    rms = _signal_rms(x, frame)
    ref = _speech_level(rms)
    if len(rms) < MIN_SPEECH_MS // FRAME_MS or ref < 50:  # no clear speech (silence, or too quiet to judge)
      return pcm, report

    silence = SILENCE_FRACTION * ref
    start, end = 0, len(rms)                       # in frames: [start, end)

    # ---- Isolated edge events first: a short unvoiced event after a pause (often after a hiss floor that sits just
    # above "silence", which hid it from the run check below) is never part of a word.
    end, removed = _drop_isolated_edge_events(x, rms, start, end, frame, rate, ref, from_end=True)
    report.burst_tail_ms += removed
    start, removed = _drop_isolated_edge_events(x, rms, start, end, frame, rate, ref, from_end=False)
    report.burst_head_ms += removed

    # ---- END: skip trailing silence, then drop a trailing run of loud, flat, unvoiced frames
    while end > start and rms[end - 1] < silence:
      end -= 1
    run = 0
    j = end - 1
    max_frames = MAX_EDGE_MS // FRAME_MS
    skipped = 0
    while j >= start and skipped < TRANSITION_FRAMES and rms[j] < TAIL_LOUD_FRACTION * ref:   # a decay ramp
      j -= 1
      skipped += 1
    while j >= start and run < max_frames and _is_burst_frame(x, j, frame, rms, ref, rate):
      run += 1
      j -= 1
    if run * FRAME_MS >= MIN_BURST_MS and j >= start:
      end = j + 1
      report.burst_tail_ms += run * FRAME_MS
      while end > start and rms[end - 1] < silence:   # silence the burst was sitting after
        end -= 1

    # ---- START: skip leading silence, then drop a leading run of loud, flat, unvoiced frames
    while start < end and rms[start] < silence:
      start += 1
    run = 0
    j = start
    skipped = 0
    while j < end and skipped < TRANSITION_FRAMES and rms[j] < TAIL_LOUD_FRACTION * ref:   # an onset ramp
      j += 1
      skipped += 1
    while j < end and run < max_frames and _is_burst_frame(x, j, frame, rms, ref, rate):
      run += 1
      j += 1
    if run * FRAME_MS >= MIN_BURST_MS and j < end:
      start = j
      report.burst_head_ms += run * FRAME_MS
      while start < end and rms[start] < silence:
        start += 1

    # Drop the hiss floor after the last word, keeping a short natural decay under the fade-out.
    quiet = QUIET_FRACTION * ref
    last = end
    while last > start and rms[last - 1] < quiet:
      last -= 1
    end = min(end, last + KEEP_DECAY_MS // FRAME_MS)
    first = start
    while first < end and rms[first] < quiet:
      first += 1
    start = max(start, first - KEEP_ONSET_MS // FRAME_MS)

    if end - start < MIN_SPEECH_MS // FRAME_MS:   # nothing sensible left: do not touch the audio
      return pcm, CleanReport()

    # The speech itself, faded at both ends, with a short pad of TRUE silence (zeros) around it. The pad is never
    # copied from the original: right after a removed burst the original is noise, not silence.
    seg_len = (end - start) * frame
    fi = min(seg_len // 4, rate * FADE_IN_MS // 1000)
    fo = min(seg_len // 4, rate * FADE_OUT_MS // 1000)
    pad = rate * KEEP_PAD_MS // 1000
    out = _render(x, start * frame, end * frame, fi, fo, pad)

    # Net change at each end, in ms (the pad is silence we add, so this can be negative if the start was tight).
    report.trimmed_head_ms = (start * frame - pad) * 1000.0 / rate
    report.trimmed_tail_ms = (len(x) - end * frame - pad) * 1000.0 / rate
    report.changed = True
    return out, report
  except Exception as exc:  # never let cleaning break generation
    logger.warning("audio clean skipped: %s", exc)
    return pcm, CleanReport()
