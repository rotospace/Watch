#!/usr/bin/env python3
"""fetch_transcript.py -- get a timestamped transcript for a YouTube video so an
agent can learn from it.

Usage:
    fetch_transcript.py <youtube-url> [--out DIR]

Tries, cheapest first:
  1. YouTube captions through yt-dlp (free, no key).
  2. Download the audio only, then transcribe it with Gemini (GEMINI_API_KEY).
  3. Hand the YouTube URL straight to Gemini (GEMINI_API_KEY). This works even
     where YouTube blocks downloads, such as cloud servers that get a
     "confirm you're not a bot" page.

Writes <out>/transcript.txt (one `[HH:MM:SS] text` line per utterance) and
<out>/meta.json. Prints a JSON summary on the last stdout line:
    {"title", "channel", "duration", "url", "transcript_source",
     "transcript_path", "meta_path"}
transcript_source is "captions", "gemini-audio", "gemini-url" or "none".
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
TRANSCRIBE_PROMPT = (
    "Transcribe the speech in this {what}. Output one line per utterance as "
    "`[HH:MM:SS] text`, using the real timestamp within the {what}. "
    "No commentary, headings or summaries, just the timestamped transcript."
)
# Clients tried in order when reading YouTube. web_safari and web_embedded
# often still return caption tracks when the default client is bot-checked.
YT_CLIENTS = ["default", "web_safari", "web_embedded", "mweb"]


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def yt_dlp_cmd(client: str) -> list[str]:
    exe = shutil.which("yt-dlp")
    if not exe:
        return []
    cmd = [exe, "--no-warnings", "--ignore-no-formats-error"]
    if client != "default":
        cmd += ["--extractor-args", f"youtube:player_client={client}"]
    return cmd


def fetch_info(url: str) -> dict:
    """Title, channel and duration. Falls back to the oEmbed endpoint."""
    best = None
    for client in YT_CLIENTS:
        base = yt_dlp_cmd(client)
        if not base:
            break
        proc = run(base + ["--skip-download", "--dump-json", url])
        if not proc.stdout.strip():
            continue
        try:
            d = json.loads(proc.stdout.splitlines()[-1])
        except json.JSONDecodeError:
            continue
        best = best or d
        # A bot-checked client can return metadata without the duration.
        if d.get("duration"):
            best = d
            break
    if best:
        return {
            "title": best.get("title"),
            "channel": best.get("channel") or best.get("uploader"),
            "duration": best.get("duration"),
            "description": best.get("description"),
            "chapters": best.get("chapters"),
        }
    try:
        import urllib.parse
        import urllib.request

        q = urllib.parse.urlencode({"url": url, "format": "json"})
        with urllib.request.urlopen(f"https://www.youtube.com/oembed?{q}", timeout=20) as r:
            d = json.load(r)
        return {"title": d.get("title"), "channel": d.get("author_name"), "duration": None}
    except Exception as e:  # noqa: BLE001
        log(f"note: could not read video metadata: {e}")
        return {"title": None, "channel": None, "duration": None}


def vtt_to_lines(vtt: str) -> list[str]:
    ts_re = re.compile(r"(\d{2}:\d{2}:\d{2})\.\d{3} --> ")
    out: list[str] = []
    current = None
    last_text = None
    for raw in vtt.splitlines():
        m = ts_re.match(raw)
        if m:
            current = m.group(1)
            continue
        line = re.sub(r"<[^>]+>", "", raw).strip()
        if not line or line.upper().startswith(("WEBVTT", "KIND:", "LANGUAGE:")) or line.isdigit():
            continue
        # Auto-captions repeat each line as the next one scrolls in.
        if line == last_text:
            continue
        last_text = line
        if current:
            out.append(f"[{current}] {line}")
    return out


def try_captions(url: str, tmp: Path) -> list[str] | None:
    for client in YT_CLIENTS:
        base = yt_dlp_cmd(client)
        if not base:
            log("note: yt-dlp is not installed (pip install yt-dlp); skipping captions.")
            return None
        for old in tmp.glob("cap*.vtt"):
            old.unlink()
        run(
            base
            + [
                "--skip-download",
                "--write-subs",
                "--write-auto-subs",
                "--sub-langs",
                "en-orig,en,en.*",
                "--sub-format",
                "vtt",
                "-o",
                str(tmp / "cap.%(ext)s"),
                url,
            ]
        )
        files = sorted(tmp.glob("cap*.vtt"), key=lambda p: ("orig" not in p.name, p.name))
        for f in files:
            lines = vtt_to_lines(f.read_text(errors="ignore"))
            if lines:
                log(f"captions: got {len(lines)} lines via yt-dlp client '{client}'")
                return lines
    log("note: no captions could be downloaded.")
    return None


def gemini_client():
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    try:
        from google import genai
    except ImportError:
        log("note: GEMINI_API_KEY is set but google-genai is missing: pip install google-genai")
        return None
    return genai.Client(api_key=key)


def gemini_generate(client, contents) -> str | None:
    from google.genai import errors as genai_errors

    for attempt in range(1, 4):
        try:
            resp = client.models.generate_content(model=GEMINI_MODEL, contents=contents)
            return (resp.text or "").strip() or None
        except genai_errors.ServerError as e:
            log(f"note: Gemini attempt {attempt}/3 failed: {e}")
            time.sleep(5 * attempt)
        except genai_errors.APIError as e:
            log(f"note: Gemini request failed: {e}")
            return None
    return None


def try_gemini_audio(url: str, tmp: Path, client) -> list[str] | None:
    for clientname in YT_CLIENTS:
        base = yt_dlp_cmd(clientname)
        if not base:
            return None
        run(base + ["-f", "ba/b", "-x", "--audio-format", "mp3", "-o", str(tmp / "audio.%(ext)s"), url])
        audio = next(iter(sorted(tmp.glob("audio.*"))), None)
        if audio and audio.stat().st_size > 0:
            break
    else:
        log("note: audio download failed; will try Gemini on the URL instead.")
        return None
    log(f"gemini: transcribing downloaded audio ({audio.stat().st_size // 1024} KB)")
    uploaded = client.files.upload(file=str(audio))
    text = gemini_generate(client, [uploaded, TRANSCRIBE_PROMPT.format(what="audio")])
    return clean_gemini(text)


def try_gemini_url(url: str, client) -> list[str] | None:
    from google.genai import types

    log("gemini: reading the YouTube URL directly")
    part = types.Part(file_data=types.FileData(file_uri=url))
    text = gemini_generate(client, types.Content(parts=[part, types.Part(text=TRANSCRIBE_PROMPT.format(what="video"))]))
    return clean_gemini(text)


def clean_gemini(text: str | None) -> list[str] | None:
    if not text:
        return None
    lines = []
    for raw in text.splitlines():
        raw = raw.strip().strip("`")
        m = re.match(r"^\[?(\d{1,2}:)?(\d{1,2}):(\d{2})\]?\s*(.+)$", raw)
        if not m:
            continue
        h = int((m.group(1) or "0:")[:-1])
        lines.append(f"[{h:02d}:{int(m.group(2)):02d}:{m.group(3)}] {m.group(4).strip()}")
    return lines or None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", help="YouTube URL")
    ap.add_argument("--out", help="output directory (defaults to a temp dir)")
    ap.add_argument(
        "--skip-captions", action="store_true", help="go straight to Gemini (for testing the fallback)"
    )
    args = ap.parse_args()

    out = Path(args.out or tempfile.mkdtemp(prefix="learn-")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="learn-tmp-"))

    info = fetch_info(args.url)
    lines, source = None, "none"
    if not args.skip_captions:
        lines = try_captions(args.url, tmp)
        source = "captions" if lines else "none"
    if not lines:
        client = gemini_client()
        if client is None:
            log("note: no captions and GEMINI_API_KEY is not set; cannot transcribe.")
        else:
            lines = try_gemini_audio(args.url, tmp, client)
            source = "gemini-audio" if lines else "none"
            if not lines:
                lines = try_gemini_url(args.url, client)
                source = "gemini-url" if lines else "none"

    transcript_path = out / "transcript.txt"
    transcript_path.write_text("\n".join(lines or []) + "\n")
    meta = {"url": args.url, **info, "transcript_source": source}
    meta_path = out / "meta.json"
    meta_path.write_text(json.dumps(meta, indent=2))
    shutil.rmtree(tmp, ignore_errors=True)

    print(f"title: {info.get('title')}")
    print(f"channel: {info.get('channel')}  duration: {info.get('duration')}s")
    print(f"transcript: {source}, {len(lines or [])} lines -> {transcript_path}")
    print(
        json.dumps(
            {
                "title": info.get("title"),
                "channel": info.get("channel"),
                "duration": info.get("duration"),
                "url": args.url,
                "transcript_source": source,
                "transcript_path": str(transcript_path),
                "meta_path": str(meta_path),
            }
        )
    )
    if not lines:
        sys.exit(3)


if __name__ == "__main__":
    main()
