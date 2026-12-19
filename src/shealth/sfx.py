"""Sound effects for the highlights video: no music, only noise beds, clicks, beeps and whooshes.

The page records when things happen (scene changes, panels popping in, counters ticking, letters
typing) with `window.collectCues(fps)`. This module turns those cues into a mono WAV per theme.
Pure standard library and deterministic: the same cues always give the same file.

There is deliberately nothing tonal that changes pitch in steps: every cue kind keeps one pitch,
so the track never forms a tune.
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

SR = 22050
TAU = 2 * math.pi
THEMES = ("retro", "space", "match", "news", "notes")


# ---------- building blocks ----------

def _noise(n: int, rng: random.Random) -> list[float]:
    r = rng.random
    return [r() * 2 - 1 for _ in range(n)]


def _lowpass(x: list[float], fc: float) -> list[float]:
    a = 1 - math.exp(-TAU * fc / SR)
    y, out = 0.0, []
    for v in x:
        y += a * (v - y)
        out.append(y)
    return out


def _highpass(x: list[float], fc: float) -> list[float]:
    return [v - l for v, l in zip(x, _lowpass(x, fc))]


def _band(x: list[float], lo: float, hi: float) -> list[float]:
    return _highpass(_lowpass(x, hi), lo)


def _env(n: int, attack: float = 0.004, decay: float | None = None, release: float = 0.02) -> list[float]:
    """Attack, then exponential decay (if given) or hold, then release, all in seconds."""
    na, nr = max(1, int(attack * SR)), max(1, int(release * SR))
    out = []
    for i in range(n):
        g = min(1.0, i / na)
        if decay:
            g *= math.exp(-max(0, i - na) / (decay * SR))
        if i > n - nr:
            g *= (n - i) / nr
        out.append(g)
    return out


def _tone(freq: float, dur: float, wave_: str = "sine", decay: float | None = None, vibrato: tuple[float, float] = (0, 0)) -> list[float]:
    n = int(dur * SR)
    env, ph, out = _env(n, decay=decay), 0.0, []
    vr, vd = vibrato
    for i in range(n):
        f = freq + (vd * math.sin(TAU * vr * i / SR) if vd else 0)
        ph += f / SR
        s = math.sin(TAU * ph) if wave_ == "sine" else (1.0 if (ph % 1) < 0.5 else -1.0)
        out.append(s * env[i])
    return out


def _burst(dur: float, lo: float, hi: float, rng: random.Random, decay: float | None = None, attack: float = 0.002) -> list[float]:
    n = int(dur * SR)
    x = _band(_noise(n, rng), lo, hi)
    return [v * g for v, g in zip(x, _env(n, attack=attack, decay=decay))]


def _sweep(dur: float, f0: float, f1: float, rng: random.Random, peak: float = 0.6) -> list[float]:
    """A whoosh: noise through a lowpass whose cutoff glides from f0 to f1, swelling to `peak` of the way."""
    n = int(dur * SR)
    x, y, out = _noise(n, rng), 0.0, []
    for i, v in enumerate(x):
        p = i / n
        fc = f0 * (f1 / f0) ** p
        y += (1 - math.exp(-TAU * fc / SR)) * (v - y)
        g = (p / peak) ** 2 if p < peak else ((1 - p) / (1 - peak)) ** 1.5
        out.append(y * g)
    return out


def _thud(dur: float = 0.35, freq: float = 62) -> list[float]:
    n = int(dur * SR)
    return [math.sin(TAU * freq * (i / SR) * (1 + 0.6 * math.exp(-i / (0.03 * SR)))) * math.exp(-i / (0.09 * SR)) for i in range(n)]


def _norm(x: list[float]) -> list[float]:
    m = max((abs(v) for v in x), default=0) or 1
    return [v / m for v in x]


class _Mix:
    def __init__(self, seconds: float):
        self.buf = [0.0] * int(seconds * SR)

    def add(self, t: float, seg: list[float], gain: float) -> None:
        start, buf = int(t * SR), self.buf
        for i, v in enumerate(seg):
            j = start + i
            if j >= len(buf):
                break
            buf[j] += v * gain

    def bed(self, seg: list[float], gain: float) -> None:
        self.add(0, seg, gain)


def _swells(n: int, rng: random.Random, period: float, depth: float) -> list[float]:
    """A slow random loudness curve between 1-depth and 1, for wind and crowds."""
    pts = [rng.random() for _ in range(int(n / (period * SR)) + 3)]
    out = []
    for i in range(n):
        p = i / (period * SR)
        k, f = int(p), p - int(p)
        f = f * f * (3 - 2 * f)
        out.append(1 - depth + depth * (pts[k] * (1 - f) + pts[k + 1] * f))
    return out


# ---------- the themes ----------

def _retro(mix, cues, n, rng):
    wind = _lowpass(_lowpass(_noise(n, rng), 500), 900)
    mix.bed([v * s for v, s in zip(_norm(wind), _swells(n, rng, 2.5, 0.7))], 0.05)
    blip, tick, typ = _tone(988, 0.07, "square", decay=0.03), _tone(1319, 0.02, "square"), _tone(1760, 0.012, "square")
    for t, kind, _ in cues:
        if kind == "scene":
            mix.add(t, _norm(_sweep(0.45, 300, 6000, rng, 0.25)), 0.18)
            mix.add(t, _tone(220, 0.12, "square", decay=0.05), 0.08)
        elif kind == "pop":
            mix.add(t, blip, 0.07)
        elif kind == "tick":
            mix.add(t, tick, 0.035)
        elif kind == "type":
            mix.add(t, typ, 0.03)


def _space(mix, cues, n, rng):
    rumble = _norm(_lowpass(_lowpass(_noise(n, rng), 90), 140))
    hum = [0.35 * math.sin(TAU * 55 * i / SR) * (0.8 + 0.2 * math.sin(TAU * 0.13 * i / SR)) for i in range(n)]
    mix.bed([r + h for r, h in zip(rumble, hum)], 0.05)
    hiss = _norm(_highpass(_noise(n, rng), 4000))
    mix.bed([v * s for v, s in zip(hiss, _swells(n, rng, 1.7, 0.9))], 0.012)
    beep, data, typ = _tone(1480, 0.09, decay=0.05), _tone(2350, 0.018), _tone(3100, 0.008)
    for t, kind, _ in cues:
        if kind == "scene":
            crackle = _burst(0.4, 700, 3500, rng)
            crackle = [v * (1 if rng.random() < 0.35 else 0.25) for v in crackle]
            mix.add(t, _norm(crackle), 0.16)
            mix.add(t + 0.42, beep, 0.09)
            mix.add(t + 0.56, beep, 0.09)
        elif kind == "pop":
            mix.add(t, beep, 0.08)
        elif kind == "tick":
            mix.add(t, data, 0.035)
        elif kind == "type":
            mix.add(t, typ, 0.022)


def _match(mix, cues, n, rng):
    crowd = _norm(_band(_noise(n, rng), 280, 1400))
    sw = _swells(n, rng, 1.2, 0.55)
    for t, kind, _ in cues:  # the crowd lifts when a new panel lands
        if kind in ("scene", "pop"):
            a, b = int(t * SR), min(n, int((t + 1.4) * SR))
            for i in range(a, b):
                p = (i - a) / (b - a)
                sw[i] += (0.7 if kind == "scene" else 0.35) * math.sin(math.pi * p)
    mix.bed([v * s for v, s in zip(crowd, sw)], 0.05)
    whistle = _tone(2900, 0.42, vibrato=(27, 160))
    clack = [a + b for a, b in zip(_burst(0.05, 1500, 5000, rng, decay=0.008), _tone(420, 0.05, decay=0.01))]
    flip = _burst(0.02, 2000, 6000, rng, decay=0.004)
    for t, kind, _ in cues:
        if kind == "scene":
            mix.add(t, whistle, 0.11)
        elif kind == "pop":
            mix.add(t, _norm(clack), 0.14)
        elif kind == "tick":
            mix.add(t, _norm(flip), 0.06)


def _news(mix, cues, n, rng):
    room = _norm(_lowpass(_noise(n, rng), 250))
    mix.bed(room, 0.03)
    clack = _norm(_burst(0.025, 1200, 4500, rng, decay=0.006))
    for t, kind, _ in cues:
        if kind == "scene":
            mix.add(max(0, t - 0.35), _norm(_sweep(0.5, 200, 7000, rng, 0.7)), 0.2)
            mix.add(t + 0.12, _thud(), 0.22)
        elif kind == "pop":
            mix.add(t, _norm(_sweep(0.18, 800, 6000, rng, 0.4)), 0.08)
        elif kind == "tick":
            mix.add(t, clack, 0.04)
        elif kind == "type":
            mix.add(t, clack, 0.05)


def _notes(mix, cues, n, rng):
    room = _norm(_lowpass(_noise(n, rng), 400))
    mix.bed(room, 0.02)
    tock = _norm([a + b for a, b in zip(_burst(0.03, 1500, 5000, rng, decay=0.006), _tone(1900, 0.03, decay=0.006))])
    for k in range(int(n / SR) + 1):  # a quiet desk clock
        mix.add(k + 0.5, tock, 0.03)
    for t, kind, _ in cues:
        if kind == "scene":
            flip = _burst(0.32, 600, 6000, rng)
            flip = [v * (0.5 + 0.5 * math.sin(TAU * 38 * i / SR) ** 2) for i, v in enumerate(flip)]
            mix.add(t, _norm(flip), 0.14)
        elif kind == "pop":
            scratch = _burst(0.22, 2500, 7000, rng, attack=0.01)
            scratch = [v * (0.4 + 0.6 * abs(math.sin(TAU * 11 * i / SR))) for i, v in enumerate(scratch)]
            mix.add(t, _norm(scratch), 0.09)
        elif kind == "type":
            mix.add(t, _norm(_burst(0.035, 3000, 8000, rng, decay=0.01)), 0.03)


_PAINTERS = {"retro": _retro, "space": _space, "match": _match, "news": _news, "notes": _notes}


def _thin(cues: list, kind: str, gap: float) -> list:
    """Drop cues of one kind that fall closer than `gap` seconds to the last kept one."""
    out, last = [], -1.0
    for c in cues:
        if c[1] == kind:
            if c[0] - last < gap:
                continue
            last = c[0]
        out.append(c)
    return out


def synth(cues: dict, out: Path) -> Path:
    """Write the sound track for `cues` (the page's collectCues result) as a 16-bit mono WAV."""
    theme = cues.get("theme") if cues.get("theme") in _PAINTERS else "retro"
    seconds = float(cues["duration"])
    events = sorted(cues["cues"], key=lambda c: c[0])
    events = _thin(_thin(events, "type", 0.065), "tick", 0.07)
    mix, rng = _Mix(seconds), random.Random(f"shealth-{theme}")
    _PAINTERS[theme](mix, events, len(mix.buf), rng)
    fade = int(0.6 * SR)
    buf = mix.buf
    for i in range(fade):
        buf[-1 - i] *= i / fade
        buf[i] *= min(1.0, i / (0.05 * SR))
    # peak-normalise, then a gentle tanh squash so quiet beds stay audible on a phone speaker
    scale, k = 1 / (max(abs(v) for v in buf) or 1), 1.8
    norm = 0.9 / math.tanh(k)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(struct.pack(f"<{len(buf)}h", *(int(32767 * norm * math.tanh(k * v * scale)) for v in buf)))
    return out
