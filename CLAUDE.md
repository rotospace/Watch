# Working preferences

## Video/media editing efficiency

- **Batch, don't iterate.** When a request implies multiple variants or steps
  (different speeds, multiple crops, several versions), do them all in one pass
  rather than waiting for a follow-up message per variant. Most turnaround
  slowness is round-trip overhead between messages, not render time.
  - For multiple speed/format variants of the same source, decode once and
    branch (ffmpeg `split`/`asplit` into parallel filter chains, then
    `concat`) instead of running a separate ffmpeg invocation per variant.
- **Preview before final.** For heavy or multi-stage edits, render a cheap,
  fast, low-res/short preview first so direction can be confirmed before
  spending time on the full-quality pass. Trade preview fidelity for speed;
  don't trade final-output fidelity for speed unless asked to.

## Front9 logo sting (`tools/logo/`)

A 2.35 s Front9 sting: the mark's bars fly in on a diagonal stagger, land
with a glow pulse, then fade out. Whoosh and chime audio is synthesised to
the same timeline. The bars are drawn as vectors, so any size stays sharp.

Setup: `pip install -r tools/logo/requirements.txt` (numpy, Pillow) and
`ffmpeg` on PATH (or `pip install imageio-ffmpeg`).

```bash
# Everything: base, loop and wordmark, in 1920x1080 and 1080x1920
python3 tools/logo/render_logo.py --all -o out/logo/

# One file
python3 tools/logo/render_logo.py -o out/sting.mp4                      # base, 16:9
python3 tools/logo/render_logo.py --variant loop -o out/loop.mp4        # seamless loop
python3 tools/logo/render_logo.py --variant wordmark -o out/end.mp4     # mark + "Front9"
python3 tools/logo/render_logo.py --vertical -o out/sting_9x16.mp4      # 1080x1920
python3 tools/logo/render_logo.py --size 1080x1080 -o out/square.mp4    # any size

# Audio only (WAV, 48 kHz) for an editor timeline
python3 tools/logo/make_logo_sound.py --variant base -o out/sting.wav
```

| Variant    | Length | What happens |
|------------|--------|--------------|
| `base`     | 2.35 s | Fly-in, glow pulse on the settle, fade to black |
| `loop`     | 2.35 s | Fly-in, glow, bars fly out the far side. First and last frame are both empty background and the audio wraps, so it tiles with no seam |
| `wordmark` | 3.40 s | Base, then the mark slides aside and "Front9" writes on (beside it in 16:9, under it in 9:16), then fades |

Useful flags: `--preview` (half size, 30 fps, fast; pair with the "preview
before final" rule above), `--sheet` (writes a 12-frame contact sheet PNG next
to the video, the quickest way to check a render without playing it),
`--no-audio`, `--fps`, `--bg`, `--fade-to`, `--mark-size`, `--text`, `--font`.

How it fits together:

- `assets/front9-mark.png` is the source logo ("F9 2026 Launch Logo" from
  Drive). `extract_bars.py` finds each bar in it, fits a capsule (two end
  points + radius + colour) and writes `bars.json`. Re-run it only if the
  logo changes: `python3 tools/logo/extract_bars.py [new.png]`.
- `sting.py` holds the one shared timeline (bar start times, settle, glow,
  fade, loop fly-out, wordmark timing). Change timing there, not in the
  render or sound scripts, so picture and sound stay in sync.
- `render_logo.py` draws frames with numpy and pipes them to ffmpeg (H.264,
  yuv420p, AAC). `make_logo_sound.py` builds the whooshes and chime from
  noise and sine partials, so there are no sample licences to worry about.
- Renders (`*.mp4`) are git-ignored. Don't commit them.
