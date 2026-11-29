"""Shared timeline for the Front9 logo sting.

render_logo.py (picture) and make_logo_sound.py (audio) both build a
Timeline from the same options, so every whoosh lands on the bar it belongs
to and the chime lands on the settle, whatever variant is rendered.

Variants
    base      2.35 s   bars fly in on a diagonal stagger, glow pulse, fade out
    loop      2.35 s   bars fly in, glow, then fly out the far side; first and
                       last frame are both the empty background, so it tiles
    wordmark  3.40 s   base, but after the settle the mark slides aside and
                       the wordmark ("Front9") writes on next to it
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
BARS_JSON = HERE / "bars.json"

# Per-bar fly-in: each bar travels FLY_DIST (in mark units, 1.0 = mark size)
# along its own axis over FLY_DUR seconds. Bars start on a diagonal wave that
# sweeps from the top-left of the mark to the bottom-right over SPREAD seconds.
FLY_DUR = 0.45
SPREAD = 0.42
FLY_DIST = 1.15
START = 0.04


def load_bars(path: Path = BARS_JSON) -> dict:
    geo = json.loads(Path(path).read_text())
    for b in geo["bars"]:
        b["p0"] = np.array(b["p0"], float)
        b["p1"] = np.array(b["p1"], float)
        b["mid"] = (b["p0"] + b["p1"]) / 2
        d = b["p1"] - b["p0"]
        b["dir"] = d / np.linalg.norm(d)  # points up-right (y is down)
    return geo


@dataclass
class Timeline:
    variant: str = "base"
    duration: float = 2.35
    bar_in: list = field(default_factory=list)    # start time of each bar's fly-in
    bar_out: list = field(default_factory=list)   # start time of each bar's fly-out (loop)
    settle: float = 0.0       # moment the last bar lands
    glow_peak: float = 0.0
    fade_start: float | None = None
    fade_end: float | None = None
    word_start: float | None = None  # wordmark: mark starts sliding aside
    word_slide: float = 0.5
    fly_dur: float = FLY_DUR
    fly_dist: float = FLY_DIST


def stagger_keys(bars: list[dict]) -> np.ndarray:
    """0..1 per bar: position along the top-left -> bottom-right diagonal."""
    k = np.array([b["mid"][1] + 0.35 * b["mid"][0] for b in bars])
    return (k - k.min()) / max(k.max() - k.min(), 1e-9)


def build(variant: str, bars: list[dict]) -> Timeline:
    if variant not in ("base", "loop", "wordmark"):
        raise ValueError(f"unknown variant {variant!r}")
    keys = stagger_keys(bars)
    tl = Timeline(variant=variant)
    tl.bar_in = [START + SPREAD * k for k in keys]
    tl.settle = max(tl.bar_in) + FLY_DUR
    tl.glow_peak = tl.settle + 0.10

    if variant == "base":
        tl.duration = 2.35
        tl.fade_start, tl.fade_end = 1.95, 2.30
    elif variant == "loop":
        tl.duration = 2.35
        # Fly out the far side on the same wave, ending on an empty frame so
        # the last frame matches the first.
        out0 = 1.40
        tl.bar_out = [out0 + SPREAD * k for k in keys]
        assert max(tl.bar_out) + FLY_DUR <= tl.duration
    else:  # wordmark
        tl.duration = 3.40
        tl.word_start = tl.glow_peak + 0.15
        tl.fade_start, tl.fade_end = 3.00, 3.35
    return tl
