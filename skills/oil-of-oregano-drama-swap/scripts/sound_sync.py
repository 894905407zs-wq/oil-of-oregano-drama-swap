#!/usr/bin/env python3
"""Which sound goes under a generated picture (user, 2026-11-11: "后半段总是有一些口型对不上").

Seedance native edit keeps the reference's mouth movement frame for frame, but the sound it generates drifts: on
2026-11-11 Nuflos G05 dropped the first line and spoke everything else 1.0 s early, Metabolae G02 spoke 0.2 s early,
while the mouths in both were identical to the source frame by frame. The recut itself was exact (0 ms on every piece).
So:
- a segment with no rewritten line takes the SOURCE sound under the generated picture (original voices, exact sync);
- a segment with a rewritten line keeps the generated sound, and its drift against the source is measured so the agent
  can rebuild the sound with `swap.py splice --audio ... --audio-window ...` when it is off.
"""
from __future__ import annotations
import oscompat  # noqa: E402,F401  (first import: UTF-8 mode on Windows, see oscompat.py)
import subprocess
from pathlib import Path
import numpy as np
import media_pipeline as media

SR = 16000
HOP = 160            # 10 ms
DRIFT_OK_MS = 80     # about two frames: below this a viewer does not see the lips slip


def envelope(path, start_s, dur_s):
    """Log speech-band energy every 10 ms."""
    raw = subprocess.run([media.binary('ffmpeg'), '-v', 'error', '-ss', f'{start_s:.4f}', '-t', f'{dur_s:.4f}', '-i', str(path), '-vn', '-ac', '1',
                          '-ar', str(SR), '-af', 'highpass=f=250,lowpass=f=3400', '-f', 's16le', '-'], capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.int16).astype(np.float32)
    n = len(a) // HOP
    if n == 0: return np.zeros(0, np.float32)
    return np.log1p(np.sqrt((a[:n * HOP].reshape(n, HOP) ** 2).mean(axis=1)))


def lag_ms(source_env, cand_env, max_ms=1500):
    """(lag, correlation): negative lag = the candidate speaks EARLIER than the source by that many ms."""
    n = min(len(source_env), len(cand_env))
    if n < 50: return 0, 0.0
    s = source_env[:n] - source_env[:n].mean(); c = cand_env[:n] - cand_env[:n].mean()
    if s.std() < 1e-6 or c.std() < 1e-6: return 0, 0.0
    s /= s.std(); c /= c.std()
    best = (-2.0, 0)
    reach = min(max_ms // 10, n // 2)                 # a short clip cannot show a lag longer than half of itself
    for k in range(-reach, reach + 1):
        v = float((c[k:] * s[:n - k]).mean()) if k >= 0 else float((c[:n + k] * s[-k:]).mean())
        if v > best[0]: best = (v, k)
    return best[1] * 10, round(best[0], 3)


def drift(master, start_s, candidate, dur_s):
    """How far the candidate's speech is from the source's at the same picture time."""
    ms, corr = lag_ms(envelope(master, start_s, dur_s), envelope(candidate, 0.0, dur_s))
    return {'ms': ms, 'corr': corr, 'ok': abs(ms) <= DRIFT_OK_MS or corr < 0.25}


def with_source_sound(candidate, master, start_s, out):
    """The candidate's picture untouched (stream copy) with the source sound of the same moments."""
    candidate, out = Path(candidate), Path(out)
    dur = float(media.probe(str(candidate))['video_duration'])
    media.ff(['-y', '-i', str(candidate), '-ss', f'{start_s:.6f}', '-t', f'{dur:.6f}', '-i', str(master), '-map', '0:v:0', '-map', '1:a:0',
              '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-t', f'{dur:.6f}', '-movflags', '+faststart', str(out)])
    return out


def _read_stereo_f32(path, start_s, dur_s, sr=48000):
    raw = subprocess.run(
        [media.binary('ffmpeg'), '-v', 'error', '-ss', f'{start_s:.6f}', '-t', f'{dur_s:.6f}', '-i', str(path),
         '-vn', '-ac', '2', '-ar', str(sr), '-f', 'f32le', '-'],
        capture_output=True, check=True,
    ).stdout
    n = (len(raw) // 8) * 2
    return np.frombuffer(raw[:n * 4], np.float32).reshape(-1, 2).copy()


def graft_rewritten_audio(candidate, master, start_s, windows, out, fade_s=0.03, pad_s=0.04, sr=48000):
    """Keep crisp original studio sound EVERYWHERE outside `windows` [(a, b), ...] (seconds relative to clip start),
    and smoothly crossfade in ONLY the candidate's rewritten phrase(s) inside `windows`.

    Eliminates Seedance 2.0 neural audio re-encoding artifacts (background whisper overlap, robotic timbre drift,
    or splice stutters) on all unchanged lines of a rewritten segment while preserving natural lip-synced new words.
    """
    import tempfile
    candidate, out = Path(candidate), Path(out)
    dur = float(media.probe(str(candidate))['video_duration'])
    src = _read_stereo_f32(master, start_s, dur, sr=sr)
    cand = _read_stereo_f32(candidate, 0.0, dur, sr=sr)
    n = max(len(src), len(cand))
    if len(src) < n:
        src = np.pad(src, ((0, n - len(src)), (0, 0)))
    if len(cand) < n:
        cand = np.pad(cand, ((0, n - len(cand)), (0, 0)))
    w = np.zeros(n, dtype=np.float32)
    fade_n = max(1, int(round(fade_s * sr)))
    for a, b in windows:
        a_s = max(0.0, float(a) - pad_s)
        b_s = min(dur, float(b) + pad_s)
        if b_s <= a_s:
            continue
        i0 = max(0, min(n, int(round(a_s * sr))))
        i1 = max(i0, min(n, int(round(b_s * sr))))
        cur = np.zeros(n, dtype=np.float32)
        cur[i0:i1] = 1.0
        # Raised-cosine fade-in before i0..i0+fade_n and fade-out at i1-fade_n..i1
        fi = min(fade_n, max(1, (i1 - i0) // 2))
        ramp_in = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fi, dtype=np.float32)))
        ramp_out = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fi, dtype=np.float32)))
        cur[i0:i0 + fi] = ramp_in
        cur[i1 - fi:i1] = np.minimum(cur[i1 - fi:i1], ramp_out)
        w = np.maximum(w, cur)
    mixed = src * (1.0 - w[:, None]) + cand * w[:, None]
    mixed = np.clip(mixed, -0.999, 0.999)
    pcm16 = (mixed * 32767.0).astype('<i2')
    with tempfile.NamedTemporaryFile(suffix='.wav', dir=out.parent, delete=False) as tf:
        wav_path = Path(tf.name)
    try:
        import wave
        with wave.open(str(wav_path), 'wb') as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm16.tobytes())
        media.ff(['-y', '-i', str(candidate), '-i', str(wav_path), '-map', '0:v:0', '-map', '1:a:0',
                  '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-ar', str(sr), '-t', f'{dur:.6f}', '-movflags', '+faststart', str(out)])
    finally:
        wav_path.unlink(missing_ok=True)
    return out
