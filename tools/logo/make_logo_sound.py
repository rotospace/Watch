#!/usr/bin/env python3
"""Synthesise the Front9 logo sting sound: whooshes + a settle chime.

Everything is generated from numpy noise and sine partials (no samples, no
licences), timed off the same timeline as the picture (sting.py):

  * one soft air whoosh per bar, panned to where that bar lands and placed at
    its fly-in (and fly-out, for the loop)
  * a longer swept "body" whoosh under the whole fly-in
  * a bell-like chime plus a low thump on the settle, timed to the glow pulse

    python3 tools/logo/make_logo_sound.py -o out/sting.wav
    python3 tools/logo/make_logo_sound.py --variant loop -o out/loop.wav

render_logo.py calls this automatically, so you only need it on its own to
grab the audio for an editor timeline. The loop variant wraps its tails
around the end so the WAV loops without a click.
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sting  # noqa: E402

SR = 48000


def svf_bandpass(x: np.ndarray, fc: np.ndarray, q: float = 0.9) -> np.ndarray:
    """Chamberlin state-variable band-pass with a per-sample cutoff."""
    f = 2 * np.sin(np.pi * np.clip(fc, 20, SR / 6) / SR)
    damp = 1.0 / q
    low = band = 0.0
    y = np.empty_like(x)
    for i in range(len(x)):  # ~100k samples: fast enough in plain Python
        low += f[i] * band
        high = x[i] - low - damp * band
        band += f[i] * high
        y[i] = band
    return y


def env_ad(n: int, attack: int, decay_tau: float) -> np.ndarray:
    t = np.arange(n, dtype=float)
    a = np.clip(t / max(attack, 1), 0, 1) ** 2
    d = np.exp(-np.clip(t - attack, 0, None) / (decay_tau * SR))
    return a * d


def place(buf: np.ndarray, sig: np.ndarray, t0: float, pan: float, gain: float, wrap: bool):
    """Add a mono signal into a stereo buffer at time t0 with equal-power pan."""
    n = buf.shape[0]
    start = int(round(t0 * SR))
    lr = np.array([np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)])
    idx = np.arange(start, start + len(sig))
    if wrap:
        idx %= n
    else:
        keep = (idx >= 0) & (idx < n)
        idx, sig = idx[keep], sig[keep]
    np.add.at(buf, idx, (sig * gain)[:, None] * lr[None, :])


def whoosh(dur: float, f_from: float, f_to: float, rng, build=False) -> np.ndarray:
    """Band-passed noise swept from f_from to f_to (Hz).

    build=False: a swell that peaks a third of the way in (a bar zipping past).
    build=True:  grows to the very end, then cuts fast (lands on the settle).
    """
    n = int(dur * SR)
    t = np.linspace(0, 1, n)
    noise = rng.standard_normal(n)
    sweep = np.exp(np.log(f_from) + (np.log(f_to) - np.log(f_from)) * t)
    y = svf_bandpass(noise, sweep, q=1.1)
    if build:
        shape = (t ** 1.6) * np.clip((1 - t) * 8, 0, 1)
    else:
        shape = np.where(t < 0.33, np.sin(np.pi / 2 * t / 0.33) ** 2,
                         np.exp(-(t - 0.33) / 0.22))
    return y * shape / (np.abs(y).max() + 1e-9)


def chime(dur: float, f0: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    # Bell-ish partials: (ratio, level, decay seconds)
    for ratio, lvl, tau in ((1.0, 1.0, 0.9), (2.0, 0.45, 0.55), (2.76, 0.30, 0.35),
                            (4.07, 0.16, 0.22), (5.40, 0.08, 0.15), (0.5, 0.25, 0.7)):
        for det in (-0.6, 0.6):  # gentle chorus
            out += lvl * np.sin(2 * np.pi * (f0 * ratio + det) * t) * np.exp(-t / tau)
    out *= np.clip(t / 0.004, 0, 1)
    return out / np.abs(out).max()


def thump(dur: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = 48 + 60 * np.exp(-t / 0.03)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * np.exp(-t / 0.16) * np.clip(t / 0.003, 0, 1)


def synth(variant: str = "base", bars_path: Path = sting.BARS_JSON, out: Path | None = None,
          width_hint: float = 1.0, seed: int = 9) -> np.ndarray:
    geo = sting.load_bars(bars_path)
    bars = geo["bars"]
    tl = sting.build(variant, bars)
    rng = np.random.default_rng(seed)
    loop = variant == "loop"
    n = int(round(tl.duration * SR))
    buf = np.zeros((n, 2))

    # Per-bar whooshes, lead-in so the peak lands as the bar arrives.
    xs = np.array([b["mid"][0] for b in bars])
    pans = np.clip(xs / (np.abs(xs).max() + 1e-9) * 0.6 * width_hint, -0.8, 0.8)
    for i, t0 in enumerate(tl.bar_in):
        w = whoosh(0.32, 1200, 5500, rng)
        place(buf, w, t0 - 0.06, pans[i], 0.10, loop)
    # Body whoosh under the whole fly-in.
    body_dur = tl.settle - tl.bar_in[0] + 0.05
    place(buf, whoosh(body_dur, 250, 3800, rng, build=True), tl.bar_in[0], 0.0, 0.28, loop)

    # Settle: chime + thump.
    place(buf, chime(1.6, 1318.5), tl.settle - 0.005, -0.15, 0.30, loop)   # E6
    place(buf, chime(1.4, 1975.5), tl.settle + 0.035, 0.2, 0.12, loop)     # B6, a touch late
    place(buf, thump(0.5), tl.settle - 0.01, 0.0, 0.45, loop)

    if loop:
        for i, t0 in enumerate(tl.bar_out):
            # Fly-out eases in, so the swish sits late in the move.
            w = whoosh(0.32, 5500, 1200, rng)
            place(buf, w, t0 + tl.fly_dur * 0.45, pans[i], 0.08, loop)
        out_body = max(tl.bar_out) + tl.fly_dur - tl.bar_out[0]
        place(buf, whoosh(out_body, 300, 3500, rng, build=True), tl.bar_out[0], 0.0, 0.2, loop)
    elif tl.word_start is not None:
        # A soft air swell as the wordmark writes on.
        place(buf, whoosh(0.7, 2500, 400, rng), tl.word_start, 0.25, 0.10, loop)
        place(buf, chime(1.2, 2637.0), tl.word_start + 0.55, 0.25, 0.06, loop)  # E7 sparkle

    if tl.fade_start is not None:
        k = np.ones(n)
        a, b = int(tl.fade_start * SR), int(tl.fade_end * SR)
        k[a:b] = np.cos(np.linspace(0, np.pi / 2, b - a)) ** 2
        k[b:] = 0
        buf *= k[:, None]

    buf *= 10 ** (-1 / 20) / (np.abs(buf).max() + 1e-9)  # peak -1 dBFS
    if out:
        write_wav(out, buf)
    return buf


def write_wav(path: Path, stereo: np.ndarray):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(stereo, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-o", "--out", type=Path, default=Path("front9_sting.wav"))
    ap.add_argument("--variant", choices=["base", "loop", "wordmark"], default="base")
    ap.add_argument("--bars", type=Path, default=sting.BARS_JSON)
    ap.add_argument("--seed", type=int, default=9, help="noise seed (change for a different whoosh)")
    a = ap.parse_args()
    buf = synth(a.variant, a.bars, a.out, seed=a.seed)
    print(f"{a.variant}: {len(buf) / SR:.2f}s -> {a.out}")


if __name__ == "__main__":
    main()
