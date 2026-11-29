#!/usr/bin/env python3
"""Render the Front9 logo sting to video.

The mark is drawn as vector capsules (from bars.json, rebuilt from the logo
PNG by extract_bars.py), anti-aliased with a signed-distance function, so it
stays sharp at any size. Frames are piped straight into ffmpeg and muxed with
the matching sound from make_logo_sound.py.

    # 2.35 s landscape sting, 1920x1080, with audio
    python3 tools/logo/render_logo.py -o out/front9_sting.mp4

    # seamless loop / wordmark end card / 1080x1920 vertical
    python3 tools/logo/render_logo.py --variant loop -o out/front9_loop.mp4
    python3 tools/logo/render_logo.py --variant wordmark -o out/front9_wordmark.mp4
    python3 tools/logo/render_logo.py --vertical -o out/front9_vertical.mp4

    # every variant in both shapes, in one go
    python3 tools/logo/render_logo.py --all -o out/

    # fast check: half size, 30 fps, plus a contact sheet PNG
    python3 tools/logo/render_logo.py --preview --sheet -o out/preview.mp4

Needs numpy, Pillow and ffmpeg on PATH (or imageio-ffmpeg installed).
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_logo_sound  # noqa: E402
import sting  # noqa: E402

FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Inter-Bold.otf",
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
    "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


# ---------------------------------------------------------------- helpers

def hex_rgb(h: str) -> np.ndarray:
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], float) / 255.0


def ease_out_back(t, s=1.4):
    t = np.clip(t, 0.0, 1.0) - 1.0
    return 1.0 + t * t * ((s + 1.0) * t + s)


def ease_in_cubic(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * t


def ease_in_out(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def smooth(a, b, t):
    """0 at a, 1 at b, smoothstep in between (handles a > b)."""
    if b == a:
        return float(t >= a)
    return float(ease_in_out((t - a) / (b - a)))


def ffmpeg_bin() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # pragma: no cover
        sys.exit("ffmpeg not found: install it or `pip install imageio-ffmpeg`")


def find_font(path: str | None) -> str | None:
    if path:
        return path
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            return p
    return None


# ---------------------------------------------------------------- drawing

class Canvas:
    """Float RGB frame + a separate glow buffer, drawn with capsule SDFs."""

    def __init__(self, w: int, h: int, bg: np.ndarray):
        self.w, self.h = w, h
        self.img = np.empty((h, w, 3), np.float32)
        self.img[:] = bg
        self.glow = np.zeros((h, w, 3), np.float32)

    def capsule(self, a, b, r, color, alpha=1.0, glow=False):
        if alpha <= 0.002:
            return
        x0 = int(max(0, np.floor(min(a[0], b[0]) - r - 2)))
        x1 = int(min(self.w, np.ceil(max(a[0], b[0]) + r + 2)))
        y0 = int(max(0, np.floor(min(a[1], b[1]) - r - 2)))
        y1 = int(min(self.h, np.ceil(max(a[1], b[1]) + r + 2)))
        if x0 >= x1 or y0 >= y1:
            return
        ys, xs = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        px, py = xs + 0.5 - a[0], ys + 0.5 - a[1]
        bx, by = b[0] - a[0], b[1] - a[1]
        bb = bx * bx + by * by
        h = np.clip((px * bx + py * by) / bb, 0, 1) if bb > 1e-9 else 0.0
        d = np.hypot(px - bx * h, py - by * h) - r
        cov = (np.clip(0.5 - d, 0, 1) * alpha)[..., None]
        reg = self.img[y0:y1, x0:x1]
        reg += (color - reg) * cov
        if glow:
            self.glow[y0:y1, x0:x1] += color * cov


def draw_mark(cv: Canvas, bars, centre, scale, tl: sting.Timeline, t: float,
              shutter: float, pop: float):
    """Draw every bar at time t with simple motion blur (sub-frame samples)."""
    cx, cy = centre
    for i, b in enumerate(bars):
        col = b["color_rgb"]
        r = b["r"] * scale * pop
        samples = []
        t_in = (t - tl.bar_in[i]) / tl.fly_dur
        moving = 0.0 < t_in < 1.0
        out = None
        if tl.bar_out:
            out = (t - tl.bar_out[i]) / tl.fly_dur
            moving = moving or 0.0 < out < 1.0
        n = 5 if moving else 1
        for k in range(n):
            ts = t - shutter * (k / max(n - 1, 1)) if n > 1 else t
            ti = (ts - tl.bar_in[i]) / tl.fly_dur
            if ti <= 0:
                continue
            off = (1.0 - ease_out_back(ti)) * tl.fly_dist       # arriving from up-right
            alpha = float(np.clip(ti * 3.0, 0, 1))
            if tl.bar_out:
                to = (ts - tl.bar_out[i]) / tl.fly_dur
                if to >= 1.0:
                    continue
                if to > 0:
                    off -= ease_in_cubic(to) * tl.fly_dist      # leaving down-left
                    alpha *= float(np.clip((1.0 - to) * 3.0, 0, 1))
            p0 = (b["p0"] * pop + b["dir"] * off) * scale
            p1 = (b["p1"] * pop + b["dir"] * off) * scale
            samples.append((p0 + (cx, cy), p1 + (cx, cy), alpha))
        for p0, p1, a in samples:
            cv.capsule(p0, p1, r, col, a / len(samples) * (n if n == 1 else 1.6),
                       glow=True)


def glow_pass(cv: Canvas, amount: float, radius: float):
    if amount <= 0.003:
        return
    small = (max(1, cv.w // 4), max(1, cv.h // 4))
    g = np.clip(cv.glow, 0, 1)
    im = Image.fromarray((g * 255).astype(np.uint8)).resize(small, Image.BILINEAR)
    im = im.filter(ImageFilter.GaussianBlur(radius / 4))
    g = np.asarray(im.resize((cv.w, cv.h), Image.BILINEAR), np.float32) / 255.0
    cv.img += g * amount
    np.clip(cv.img, 0, 1, out=cv.img)


class Wordmark:
    """Pre-rendered wordmark (one RGBA strip per letter) for the end card."""

    def __init__(self, text: str, accent_from: int, height_px: int, font_path,
                 white, accent):
        font = (ImageFont.truetype(font_path, height_px) if font_path
                else ImageFont.load_default())
        self.letters = []
        x = 0
        for i, ch in enumerate(text):
            col = accent if i >= accent_from else white
            l, t, r, btm = font.getbbox(ch)
            adv = font.getlength(ch)
            im = Image.new("L", (int(r - min(l, 0)) + 4, int(btm) + 4), 0)
            ImageDraw.Draw(im).text((-min(l, 0) + 2, 2), ch, font=font, fill=255)
            self.letters.append((x + min(l, 0) - 2, np.asarray(im, np.float32) / 255.0, col))
            x += adv
        self.width = x
        self.cap_top = font.getbbox("F")[1]
        self.cap_h = font.getbbox("F")[3] - self.cap_top

    def draw(self, cv: Canvas, left: float, cap_centre_y: float, t: float):
        """t: 0..1 reveal progress. Letters slide up 0.25 cap + fade, staggered."""
        n = len(self.letters)
        for i, (dx, a, col) in enumerate(self.letters):
            lt = np.clip((t * (1 + 0.5) - i * 0.5 / n) / 1.0, 0, 1) if n else 1
            lt = float(ease_in_out(lt))
            if lt <= 0:
                continue
            y = cap_centre_y - self.cap_h / 2 - self.cap_top - 2 + (1 - lt) * 0.25 * self.cap_h
            x = left + dx
            xi, yi = int(round(x)), int(round(y))
            h, w = a.shape
            sx0, sy0 = max(0, -xi), max(0, -yi)
            ex, ey = min(w, cv.w - xi), min(h, cv.h - yi)
            if ex <= sx0 or ey <= sy0:
                continue
            reg = cv.img[yi + sy0:yi + ey, xi + sx0:xi + ex]
            cov = (a[sy0:ey, sx0:ex] * lt)[..., None]
            reg += (col - reg) * cov


# ---------------------------------------------------------------- render

def render(variant: str, out: Path, width: int, height: int, fps: int,
           audio: bool, bars_path: Path, mark_size: float | None,
           bg_hex: str | None, fade_to_hex: str, text: str, accent_from: int,
           font: str | None, sheet: bool, crf: int):
    geo = sting.load_bars(bars_path)
    bars = geo["bars"]
    for b in bars:
        b["color_rgb"] = hex_rgb(b["color"]).astype(np.float32)
    tl = sting.build(variant, bars)
    bg = hex_rgb(bg_hex or geo["background"]).astype(np.float32)
    fade_to = hex_rgb(fade_to_hex).astype(np.float32)

    vertical = height > width
    short = min(width, height)
    scale = (mark_size or (0.62 if vertical else 0.42)) * short
    if variant == "wordmark" and not vertical:
        scale *= 0.85

    colours = sorted({b["color"] for b in bars},
                     key=lambda c: -hex_rgb(c).sum())  # brightest first
    white = hex_rgb(colours[0]).astype(np.float32)
    accent = hex_rgb(colours[-1]).astype(np.float32)

    word = None
    if variant == "wordmark":
        word = Wordmark(text, accent_from, int(scale * (0.30 if not vertical else 0.36)),
                        find_font(font), white, accent)

    # Mark rest position and (wordmark) end position.
    cx0, cy0 = width / 2, height / 2
    if word:
        gap = 0.16 * scale
        mark_w = scale * geo["aspect"]
        if vertical:
            group_h = scale + gap + word.cap_h
            end_mark = (cx0, cy0 - group_h / 2 + scale / 2)
            word_left = cx0 - word.width / 2
            word_cy = end_mark[1] + scale / 2 + gap + word.cap_h / 2
        else:
            group_w = mark_w + gap + word.width
            end_mark = (cx0 - group_w / 2 + mark_w / 2, cy0)
            word_left = end_mark[0] + mark_w / 2 + gap
            word_cy = cy0
    total = int(round(tl.duration * fps))
    shutter = 0.5 / fps

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="f9sting_"))
    wav = tmp / "sting.wav"
    cmd = [ffmpeg_bin(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
           "-r", str(fps), "-i", "-"]
    if audio:
        make_logo_sound.synth(variant, bars_path=bars_path, out=wav, width_hint=1.0)
        cmd += ["-i", str(wav), "-c:a", "aac", "-b:a", "192k", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    sheet_frames = []
    sheet_at = set(np.linspace(0, total - 1, 12).round().astype(int))
    for f in range(total):
        t = f / fps
        cv = Canvas(width, height, bg)
        # Settle pop: tiny scale bump in time with the glow.
        pop = 1.0 + 0.025 * np.exp(-((t - tl.glow_peak) / 0.09) ** 2)
        centre = (cx0, cy0)
        if word:
            s = smooth(tl.word_start, tl.word_start + tl.word_slide, t)
            centre = (cx0 + (end_mark[0] - cx0) * s, cy0 + (end_mark[1] - cy0) * s)
        draw_mark(cv, bars, centre, scale, tl, t, shutter, pop)
        g = 0.18 + 0.85 * np.exp(-((t - tl.glow_peak) / 0.16) ** 2) \
            if t > tl.glow_peak else 0.18 + 0.85 * np.exp(-((t - tl.glow_peak) / 0.07) ** 2)
        glow_pass(cv, g, radius=0.09 * scale)
        if word and t > tl.word_start:
            word.draw(cv, word_left, word_cy,
                      (t - tl.word_start - 0.12) / 0.75)
        if tl.fade_start is not None and t > tl.fade_start:
            k = smooth(tl.fade_start, tl.fade_end, t)
            cv.img += (fade_to - cv.img) * k
        frame = (np.clip(cv.img, 0, 1) * 255 + 0.5).astype(np.uint8)
        proc.stdin.write(frame.tobytes())
        if sheet and f in sheet_at:
            sheet_frames.append((t, Image.fromarray(frame)))
    proc.stdin.close()
    if proc.wait() != 0:
        sys.exit(f"ffmpeg failed for {out}")
    shutil.rmtree(tmp, ignore_errors=True)

    if sheet:
        write_sheet(sheet_frames, out.with_suffix(".sheet.png"))
    print(f"{variant:9s} {width}x{height}@{fps} {tl.duration:.2f}s -> {out}")
    return out


def write_sheet(frames, path: Path, cols: int = 4):
    tw = 360
    th = int(tw * frames[0][1].height / frames[0][1].width)
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * (th + 18)), (0, 0, 0))
    d = ImageDraw.Draw(sheet)
    for i, (t, im) in enumerate(frames):
        x, y = (i % cols) * tw, (i // cols) * (th + 18)
        sheet.paste(im.resize((tw, th), Image.LANCZOS), (x, y))
        d.text((x + 4, y + th + 3), f"{t:.2f}s", fill=(200, 200, 200))
    sheet.save(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-o", "--out", type=Path, default=Path("front9_sting.mp4"),
                    help="output .mp4 (or a folder with --all)")
    ap.add_argument("--variant", choices=["base", "loop", "wordmark"], default="base")
    ap.add_argument("--vertical", action="store_true", help="1080x1920 (9:16) instead of 1920x1080")
    ap.add_argument("--size", help="explicit WxH, e.g. 1080x1080 (overrides --vertical)")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--preview", action="store_true", help="half size, 30 fps, faster encode")
    ap.add_argument("--all", action="store_true",
                    help="render base, loop and wordmark in landscape and vertical into --out folder")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--mark-size", type=float, help="mark height as a fraction of the short side")
    ap.add_argument("--bg", help="background colour (default: from the logo PNG)")
    ap.add_argument("--fade-to", default="#000000", help="colour the sting fades out to")
    ap.add_argument("--text", default="Front9", help="wordmark text")
    ap.add_argument("--accent-from", type=int, default=5,
                    help="wordmark letters from this index on use the accent colour (5 = the '9')")
    ap.add_argument("--font", help="TTF/OTF for the wordmark (default: first bold sans found)")
    ap.add_argument("--bars", type=Path, default=sting.BARS_JSON)
    ap.add_argument("--sheet", action="store_true", help="also write a 12-frame contact sheet PNG")
    ap.add_argument("--crf", type=int, default=16)
    a = ap.parse_args()

    def dims(vertical):
        if a.size:
            w, h = map(int, a.size.lower().split("x"))
        else:
            w, h = (1080, 1920) if vertical else (1920, 1080)
        if a.preview:
            w, h = w // 2 // 2 * 2, h // 2 // 2 * 2
        return w, h

    fps = 30 if a.preview else a.fps
    common = dict(fps=fps, audio=not a.no_audio, bars_path=a.bars, mark_size=a.mark_size,
                  bg_hex=a.bg, fade_to_hex=a.fade_to, text=a.text,
                  accent_from=a.accent_from, font=a.font, sheet=a.sheet,
                  crf=28 if a.preview else a.crf)
    if a.all:
        for vertical in (False, True):
            w, h = dims(vertical)
            tag = "vertical" if vertical else "landscape"
            for v in ("base", "loop", "wordmark"):
                render(v, a.out / f"front9_{v}_{tag}.mp4", w, h, **common)
    else:
        w, h = dims(a.vertical)
        render(a.variant, a.out, w, h, **common)


if __name__ == "__main__":
    main()
