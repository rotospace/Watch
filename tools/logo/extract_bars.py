#!/usr/bin/env python3
"""Rebuild the Front9 mark's bar geometry from the logo PNG.

The mark is a set of rounded bars ("capsules") on a dark background. This
script finds each bar as a connected blob, fits a straight capsule to it
(two end points plus a thickness) and saves the result as JSON in a
resolution-free unit space, so render_logo.py can draw the bars as vectors
at any size.

    python3 tools/logo/extract_bars.py                       # defaults
    python3 tools/logo/extract_bars.py path/to/logo.png -o tools/logo/bars.json

Output JSON:
    {
      "background": "#131b2b",
      "bars": [{"p0": [x, y], "p1": [x, y], "r": radius, "color": "#rrggbb"}, ...]
    }
Coordinates are normalised so the mark's bounding box is centred on (0, 0)
and its larger side spans 1.0. Bars are sorted top to bottom, then left to
right, which is the order the sting flies them in.

Needs only numpy and Pillow.
"""
from __future__ import annotations

import argparse
import json
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
DEFAULT_PNG = HERE / "assets" / "front9-mark.png"
DEFAULT_OUT = HERE / "bars.json"


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(round(c)) for c in rgb)


def _label(mask: np.ndarray) -> list[np.ndarray]:
    """4-connected components of a boolean mask -> list of (N, 2) [y, x] arrays."""
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    comps = []
    for y0, x0 in zip(*np.nonzero(mask)):
        if seen[y0, x0]:
            continue
        q = deque([(y0, x0)])
        seen[y0, x0] = True
        pts = []
        while q:
            y, x = q.popleft()
            pts.append((y, x))
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    q.append((ny, nx))
        comps.append(np.array(pts))
    return comps


def extract(png: Path, min_area: int = 40) -> dict:
    img = np.asarray(Image.open(png).convert("RGB")).astype(float)
    h, w, _ = img.shape

    # Background = the most common colour along the image border.
    border = np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]])
    bg = np.median(border, axis=0)

    dist = np.linalg.norm(img - bg, axis=2)
    mask = dist > 0.45 * dist.max()
    core = dist > 0.8 * dist.max()

    bars = []
    for comp in _label(mask):
        if len(comp) < min_area:
            continue
        ys, xs = comp[:, 0].astype(float), comp[:, 1].astype(float)
        pts = np.stack([xs, ys], axis=1)
        c = pts.mean(axis=0)
        # Principal axis = bar direction.
        _, _, vt = np.linalg.svd(pts - c, full_matrices=False)
        d = vt[0]
        if d[0] < 0:  # always point left -> right
            d = -d
        n = np.array([-d[1], d[0]])
        t = (pts - c) @ d
        s = (pts - c) @ n
        # Thickness from the perpendicular spread (robust to anti-aliasing).
        thick = np.percentile(s, 99) - np.percentile(s, 1) + 1.0
        r = thick / 2.0
        t0, t1 = t.min() + r, t.max() - r
        p0, p1 = c + d * t0, c + d * t1
        sel = core[comp[:, 0], comp[:, 1]]
        col = np.median(img[comp[sel, 0], comp[sel, 1]], axis=0) if sel.any() else \
            np.median(img[comp[:, 0], comp[:, 1]], axis=0)
        bars.append({"p0": p0, "p1": p1, "r": r, "color": _hex(col)})

    if not bars:
        raise SystemExit(f"no bars found in {png}")

    # Tidy up raster noise: the bars are drawn parallel, with one thickness
    # and a small palette, so snap angle, radius and colour to shared values.
    angles = [np.arctan2(*(b["p1"] - b["p0"])[::-1]) for b in bars]
    ang = float(np.median(angles))
    d = np.array([np.cos(ang), np.sin(ang)])
    r_med = float(np.median([b["r"] for b in bars]))
    for b in bars:
        mid, half = (b["p0"] + b["p1"]) / 2, np.linalg.norm(b["p1"] - b["p0"]) / 2
        b["p0"], b["p1"], b["r"] = mid - d * half, mid + d * half, r_med
    groups: list[list[dict]] = []
    for b in bars:
        rgb = np.array([int(b["color"][i:i + 2], 16) for i in (1, 3, 5)], float)
        b["_rgb"] = rgb
        for g in groups:
            if np.linalg.norm(g[0]["_rgb"] - rgb) < 60:
                g.append(b)
                break
        else:
            groups.append([b])
    for g in groups:
        col = _hex(np.median([b["_rgb"] for b in g], axis=0))
        for b in g:
            b["color"] = col
            del b["_rgb"]

    # Normalise: bbox of all capsules centred on 0, larger side = 1.
    xs = [p[0] + k * b["r"] for b in bars for p in (b["p0"], b["p1"]) for k in (-1, 1)]
    ys = [p[1] + k * b["r"] for b in bars for p in (b["p0"], b["p1"]) for k in (-1, 1)]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    scale = max(max(xs) - min(xs), max(ys) - min(ys))

    out = []
    for b in bars:
        p0 = (b["p0"] - (cx, cy)) / scale
        p1 = (b["p1"] - (cx, cy)) / scale
        out.append({
            "p0": [round(float(p0[0]), 5), round(float(p0[1]), 5)],
            "p1": [round(float(p1[0]), 5), round(float(p1[1]), 5)],
            "r": round(float(b["r"] / scale), 5),
            "color": b["color"],
        })
    # Top-to-bottom by mid-point, then left-to-right.
    out.sort(key=lambda b: (round((b["p0"][1] + b["p1"][1]) / 2, 2),
                            (b["p0"][0] + b["p1"][0]) / 2))
    return {"source": png.name, "background": _hex(bg),
            "aspect": round((max(xs) - min(xs)) / (max(ys) - min(ys)), 5),
            "bars": out}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("png", nargs="?", type=Path, default=DEFAULT_PNG)
    ap.add_argument("-o", "--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    geo = extract(args.png)
    args.out.write_text(json.dumps(geo, indent=2) + "\n")
    print(f"{len(geo['bars'])} bars -> {args.out}")
    for i, b in enumerate(geo["bars"]):
        print(f"  {i}: {b['color']} {b['p0']} -> {b['p1']} r={b['r']}")


if __name__ == "__main__":
    main()
