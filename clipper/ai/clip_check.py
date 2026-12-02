"""Second look: Gemini watches ONE cut clip (video and audio) and judges it like the Claude judge does.

The watch step only sees 15-minute chunks at low resolution. This check sees the exact clip at a readable size,
with the transcript and the campaign brief, and decides if it works alone, where it should start and end, and
what the hook and title should say. It returns the same dict as clipper.ai.judge, so everything after it
(face tracking, rendering, review) is unchanged.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from . import gemini_video as gv
from .judge import validate
from .providers import ProviderError

SCHEMA = {"type": "OBJECT", "properties": {
    "standalone": {"type": "BOOLEAN"}, "score": {"type": "INTEGER"},
    "category": {"type": "STRING", "enum": ["funny", "hype", "fail", "clutch", "wholesome", "rage", "other"]},
    "event_seen": {"type": "STRING"}, "hook_matches_video": {"type": "BOOLEAN"},
    "start_s": {"type": "NUMBER"}, "end_s": {"type": "NUMBER"}, "hook_text": {"type": "STRING"},
    "title": {"type": "STRING"}, "emphasize": {"type": "ARRAY", "items": {"type": "STRING"}},
    "payoff_text": {"type": "STRING"}, "reasons": {"type": "STRING"},
    "violations": {"type": "ARRAY", "items": {"type": "STRING"}}, "needs_context": {"type": "BOOLEAN"}},
    "required": ["standalone", "score", "category", "event_seen", "hook_matches_video", "start_s", "end_s",
                 "hook_text", "title", "emphasize", "payoff_text", "reasons", "violations", "needs_context"]}

SYSTEM = """You are the final reviewer of a short-form channel that posts GTA 6 stream clips on TikTok and YouTube Shorts.
You are given one candidate clip with video and audio (the game plus the streamer's webcam and voice).
Watch it and decide if it works as a STANDALONE vertical short that a stranger would watch to the end.

Be strict. Most candidates are not good enough; a score of 7 or more means you would post it yourself.
- Something clear must visibly HAPPEN (stunt, crash, fail, chase, fight, funny glitch) or the streamer must say or do
  something genuinely funny or shocking, and it must land before the clip ends.
- The streamer's reaction to the event should be in the clip.
- The hook banner must be TRUE to what the video shows. Set hook_matches_video=false if you cannot see what the hook claims.
- payoff_text names what the clip ends on (max 10 words). If nothing lands before the end, use "" and standalone=false.
- Reject (standalone=false) story cutscenes, scripted dialogue scenes, mission briefings, menus and maps, plain driving or
  walking with nothing happening, the streamer only talking, ending/plot spoilers, in-game TV/radio, money glitches,
  clips where music is the main audio, dead air, and anything against the campaign brief.
- Put these in violations: nudity or sexual scenes, other games' names or logos on screen that the brief forbids,
  hateful content, anything the brief forbids.
- Never write 'GTA 5' or another game's name in hook_text or title; say 'GTA 6'.
- Times are seconds from the start of THIS clip. Start a moment before the event (about 2 seconds of setup), end right
  after the payoff or reaction. Keep 12-40 seconds; never cut a sentence in half.
- hook_text: max 8 words, the on-screen banner. title: post title, max 70 characters, no hashtags.
- emphasize: up to 3 words from the spoken lines worth highlighting in the captions.
- event_seen: one sentence on what you actually see and hear happen.
The campaign brief: %s
%s"""


def cut_for_check(video: Path, start: float, length: float, out: Path) -> Path:
    """A small, readable copy of just this window (540p, mono audio) to send to Gemini."""
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{length:.2f}",
                    "-i", str(video), "-vf", "scale=-2:540,fps=15", "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "29", "-c:a", "aac", "-ac", "1", "-b:a", "64k", str(out)],
                   check=True, capture_output=True)
    return out


def check_clip(clip_file: Path, row: dict, words: list[dict], window_len: float, cfg: dict,
               brief: str | None, learned: str = "") -> dict:
    """Judge one clip file. `row` is the score-sheet row (what the watch step saw); `words` are the spoken
    words with times relative to the clip start. Returns a judge dict; raises ProviderError when Gemini fails."""
    watch = row.get("watch") or {}
    note = {"clip_seconds": round(window_len, 1),
            "the_finder_saw": {k: watch.get(k) for k in ("event", "reaction", "hook", "payoff", "kind") if watch.get(k)},
            "transcript_words": [[w["w"], w["s"], w["e"]] for w in words]}
    reply = gv.ask(SYSTEM % (brief or "none", learned), [gv.inline_part(clip_file),
                   {"text": "Judge this clip. Notes from the first pass (verify, do not trust):\n"
                            + json.dumps(note, ensure_ascii=False)}],
                   SCHEMA, cfg, resolution="medium", max_out=2000, timeout=180)
    j = validate(json.loads(reply.text), window_len)
    if not j.get("hook_matches_video", True):
        j["violations"] = [*j.get("violations", []), "hook does not match the video"]
    j["source"] = reply.source
    j["usage"] = {"in": reply.tokens_in, "out": reply.tokens_out}
    return j


__all__ = ["check_clip", "cut_for_check", "ProviderError"]
