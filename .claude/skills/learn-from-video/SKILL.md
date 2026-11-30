---
name: learn-from-video
description: Turn a YouTube video into a reusable Claude skill. Pulls the video's transcript (captions first, Gemini as a fallback), extracts the method it teaches, and writes a new .claude/skills/<name>/SKILL.md. Use when the user says "watch and learn", "learn this video", "turn this video into a skill", or pastes a tutorial link and wants Claude to be able to do what it teaches.
---

# Learn from a video

Watch a tutorial once, keep what it teaches forever. The output is a new
project skill that lets Claude apply the video's method on demand, with
the video cited as its source.

## Steps

1. **Get the transcript.**
   ```
   python3 .claude/skills/learn-from-video/scripts/fetch_transcript.py "<youtube-url>" --out /tmp/learn-<video-id>
   ```
   Needs `yt-dlp` (`pip install yt-dlp`). The script tries, in order:
   - YouTube captions through yt-dlp, rotating player clients
     (`web_safari`, `web_embedded`, `mweb`) when the default one hits
     YouTube's "confirm you're not a bot" check. Free, no key.
   - Audio download, then Gemini transcription.
   - The YouTube URL handed straight to Gemini, which works even where
     YouTube blocks downloads.

   The Gemini steps need `GEMINI_API_KEY` in the environment and
   `pip install google-genai`. Never ask the user to paste the key into
   chat and never write it to a file in the repo; it belongs in the
   shell or the cloud environment's settings.

   The last stdout line is JSON with `title`, `channel`, `duration`,
   `transcript_source` and `transcript_path`. `meta.json` next to the
   transcript also holds the description and chapters. Exit code 3 means
   no transcript; tell the user why (no captions, no key) and stop.

2. **Read the whole transcript and the description.** Don't skim. Note
   timestamps as you go.

3. **Pull out the teachable method.** Separate:
   - the core claim or thesis (what the video says most people get wrong),
   - the steps, frameworks, templates or scripts it teaches, in order,
   - concrete examples it gives (keep them; they make the skill usable),
   - numbers and rules of thumb (prices, frequencies, ratios),
   - what is pitch or promotion (sponsor reads, "join my course"). Drop
     these from the skill.

   If you want visual detail too (slides, on-screen code, UI clicks), run
   the `watch` skill on the same URL and read the frames.

4. **Write the skill** at `.claude/skills/<kebab-name>/SKILL.md`. Name it
   after what it lets Claude *do*, not after the video
   (`substack-high-ticket-clients`, not `ayodeji-video`). Use this shape:

   ```markdown
   ---
   name: <kebab-name>
   description: <what it does + when to use it, with trigger phrases>
   ---

   # <Title>

   Source: [<video title>](<url>) by <channel>, learned <YYYY-MM-DD>.

   ## When to use this
   ## The core idea
   ## Steps            <- the method, each step citing [mm:ss]
   ## Templates        <- scripts, outlines, prompts, rewritten to be reusable
   ## Rules of thumb   <- the numbers
   ## How to run it with the user   <- what to ask them first, what to produce
   ## Limits           <- what the video claims but doesn't prove; inference marked as inference
   ```

   Write instructions to Claude, in the imperative. Turn every example
   into a pattern Claude can reuse with the user's own niche. Cite
   timestamps so a reader can check the source. Keep it under ~250 lines.

5. **Save the transcript beside the skill** as
   `.claude/skills/<kebab-name>/references/transcript.md` with the title,
   URL and channel at the top, so the skill can be re-checked later
   without fetching the video again.

6. **Tell the user** the skill's name, a three-line summary of what it
   teaches, and how to invoke it.

## Notes

- Captions from YouTube's auto-ASR have no punctuation guarantees and
  mishear names. Fix obvious mishearings in the skill, not in the saved
  transcript.
- If the video teaches nothing actionable (vlog, opinion piece), say so
  instead of inventing a method.
- One video, one skill. If a second video covers the same method, update
  the existing skill and add the new source.
