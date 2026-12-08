"""Cough recordings: decode any browser or phone recording, find the coughs, and check the recording is usable.

The same cough-fragment rule is used at training time (CODA TB cough set, ~0.5 s Hyfe fragments) and at
screening time, so the model sees the same kind of input in both places:
  each cough = a 0.5 s fragment starting just before the burst, zero-padded to HeAR's 2 s input.
"""
from __future__ import annotations

import io
import subprocess
import tempfile
import wave

import numpy as np

SR = 16000          # HeAR input rate
CLIP = 2 * SR       # HeAR input length
FRAGMENT_S = 0.5    # matches the CODA (Hyfe) cough fragments
PRE_ONSET_S = 0.03
MAX_COUGHS = 12


class AudioError(ValueError):
    pass


def decode(data: bytes, suffix: str = "") -> np.ndarray:
    """Any container ffmpeg reads (webm/opus from Chrome, mp4/aac from Safari, wav, ogg) -> mono 16 kHz float32."""
    if not data:
        raise AudioError("The recording is empty")
    with tempfile.NamedTemporaryFile(suffix=suffix or ".bin") as f:  # a file, not a pipe: mp4 needs seeking
        f.write(data)
        f.flush()
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", f.name, "-ac", "1", "-ar",
                            str(SR), "-f", "f32le", "pipe:1"], capture_output=True, timeout=60)
    if r.returncode != 0 or not r.stdout:
        raise AudioError("Could not read the recording: " + (r.stderr.decode(errors="ignore").strip()[:160] or
                                                               "unsupported format"))
    return np.frombuffer(r.stdout, np.float32).copy()


def wav_bytes(x: np.ndarray, sr: int = SR) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def _frames_db(x: np.ndarray, frame: int, hop: int) -> np.ndarray:
    if len(x) < frame:
        x = np.pad(x, (0, frame - len(x)))
    n = 1 + (len(x) - frame) // hop
    idx = np.arange(frame)[None, :] + hop * np.arange(n)[:, None]
    rms = np.sqrt(np.mean(x[idx] ** 2, axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-9)


def find_coughs(x: np.ndarray, sr: int = SR) -> tuple[list[tuple[int, int]], dict]:
    """Explosive sound events: frames >= 18 dB above the noise floor, 0.08-1.5 s long, gaps < 0.12 s merged.

    Returns ([(start, end) samples], stats). A deliberately simple detector for solicited coughs in a quiet room;
    the quality gate tells the health worker to retake when it hears too few clean events.
    """
    frame, hop = int(0.02 * sr), int(0.01 * sr)
    db = _frames_db(x, frame, hop)
    floor = float(np.percentile(db, 20))
    peak = float(db.max())
    thr = max(floor + 18.0, peak - 30.0)
    active = db > thr
    events: list[list[int]] = []
    for i, a in enumerate(active):
        if not a:
            continue
        if events and i - events[-1][1] <= int(0.12 / 0.01):
            events[-1][1] = i
        else:
            events.append([i, i])
    out = []
    for s, e in events:
        dur = (e - s + 1) * 0.01
        if 0.08 <= dur <= 1.5:
            out.append((s * hop, min(len(x), e * hop + frame)))
    return out[:MAX_COUGHS], {"noise_floor_db": round(floor, 1), "peak_db": round(peak, 1),
                              "snr_db": round(peak - floor, 1)}


def fragment(x: np.ndarray, start: int, sr: int = SR) -> np.ndarray:
    """0.5 s from just before the cough burst, zero-padded to 2 s (HeAR's input)."""
    a = max(0, start - int(PRE_ONSET_S * sr))
    seg = x[a: a + int(FRAGMENT_S * sr)]
    return np.pad(seg, (0, CLIP - len(seg))).astype(np.float32)


def pad_fragment(seg: np.ndarray) -> np.ndarray:
    """A pre-cut cough fragment (training data) -> the same 2 s input: first 0.5 s, zero-padded."""
    seg = np.asarray(seg, np.float32)[: int(FRAGMENT_S * SR)]
    return np.pad(seg, (0, CLIP - len(seg)))


def analyse(x: np.ndarray, sr: int = SR) -> dict:
    """Coughs + quality gate for a solicited-cough recording ("cough strongly 5 times")."""
    dur = len(x) / sr
    coughs, stats = find_coughs(x, sr)
    clipped = float(np.mean(np.abs(x) > 0.99)) if len(x) else 0.0
    reasons = []
    if dur < 2:
        reasons.append("Recording too short: record for about 10 seconds")
    if len(coughs) < 3:
        reasons.append(f"Only {len(coughs)} cough{'s' if len(coughs) != 1 else ''} heard: ask for 5 strong coughs")
    if stats["snr_db"] < 20:
        reasons.append("Too much background noise: move somewhere quieter")
    if clipped > 0.02:
        reasons.append("Too loud: hold the phone about 30 cm from the mouth")
    return {"duration_s": round(dur, 1), "coughs": len(coughs), "segments": coughs, "clipped_fraction":
            round(clipped, 4), **stats, "ok": not reasons, "reasons": reasons}
