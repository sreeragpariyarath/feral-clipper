"""Step: Gemini watches the whole stream (video and audio) and picks the best moments."""
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed

from clipper.common import duration_of, read_json, write_json
from clipper.detect import moments as mo

from ..context import Ctx
from ._common import FFMPEG_QUIET, uses_gemini

VERSION = 1          # bump when the prompt or schema changes: cached chunk answers are asked again
PER_CHUNK = 6        # best moments asked for per 15-minute chunk
WORKERS = 3          # chunks prepared and asked at the same time

SCHEMA = {"type": "OBJECT", "properties": {"moments": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
    "start_s": {"type": "NUMBER"}, "end_s": {"type": "NUMBER"}, "score": {"type": "INTEGER"},
    "kind": {"type": "STRING", "enum": ["stunt", "crash", "fail", "chase", "funny_line", "rage", "surprise",
                                        "discovery", "fight", "other"]},
    "event": {"type": "STRING"}, "reaction": {"type": "STRING"}, "hook": {"type": "STRING"},
    "payoff": {"type": "STRING"}, "standalone": {"type": "BOOLEAN"}},
    "required": ["start_s", "end_s", "score", "kind", "event", "reaction", "hook", "payoff", "standalone"]}}},
    "required": ["moments"]}

SYSTEM = """You are the editor of a short-form channel (TikTok, YouTube Shorts) that cuts GTA 6 livestreams into 15-40 second clips.
You are given a chunk of a livestream with video and audio: the game, and the streamer's webcam with his voice.
Find the moments that would make people stop scrolling.

A good moment has ALL of these:
1. Something clearly happens on screen that a stranger understands in two seconds: a stunt, a crash, a mission fail,
   a chase, a fight, an explosion, a surprising discovery, a glitch. OR the streamer says something genuinely funny
   or shocking that lands within the clip.
2. The streamer reacts (shout, laugh, shock, rage, a funny line). A reaction to the event makes the clip.
3. It ends right after the payoff (the crash, the result, the punchline), with no dead air.
4. It needs no earlier context. A viewer who never saw the stream gets it.

Do NOT pick:
- story cutscenes, scripted dialogue scenes, mission briefings, menus, maps, loading, phone screens;
- plain driving, flying or walking with nothing happening, or the streamer just talking to chat;
- anything with nudity or sexual scenes, or strip clubs; hidden-screen moments;
- parts where game music or the in-game radio is the main sound.
If a chunk has nothing good, return an empty list. Quality beats quantity: at most %d moments, best first.

For every moment give times in SECONDS from the start of THIS video (not minutes:seconds), start a few seconds
before the event so the setup is visible, end just after the payoff. Length 15-40 s.
- score: 1-10, how likely a stranger watches to the end and shares it. 8+ is rare.
- kind: what type of moment.
- event: what visibly happens, one sentence, only what you can see or hear.
- reaction: what the streamer does or says in response.
- hook: the text banner for the first seconds, max 7 words, true to what happens (a question or a shocked line works).
- payoff: what the clip ends on, max 10 words.
- standalone: true only if it works with no context.
The brief for this channel's campaign: %s
%s"""


def _proxy(video, start: float, length: float, out) -> None:
    """Small copy of one chunk (360p, 2 fps, mono audio): about 25 MB per 15 minutes, quick to upload."""
    subprocess.run(FFMPEG_QUIET + ["-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", str(video),
                                   "-vf", "scale=-2:360,fps=2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
                                   "-c:a", "aac", "-ac", "1", "-b:a", "48k", str(out)],
                   check=True, capture_output=True)


def _watch_chunk(ctx: Ctx, video, start: float, end: float, no: int, system: str) -> dict:
    from clipper.ai import gemini_video as gv
    cache = ctx.auto / "watch" / f"chunk{no:02d}.json"
    saved = read_json(cache) if cache.exists() else None
    if saved and saved.get("version") == VERSION and saved.get("span") == [start, end]:
        return saved
    proxy = cache.with_suffix(".mp4")
    up = None
    try:
        _proxy(video, start, end - start, proxy)
        up = gv.upload(proxy)
        gv.wait_active(up.name)
        reply = gv.ask(system, [gv.file_part(up), {"text": "Find the best moments in this video."}], SCHEMA, ctx.cfg,
                       resolution="low", max_out=8000)
    finally:
        if up:
            gv.delete(up.name)
        proxy.unlink(missing_ok=True)
    import json
    raw = json.loads(reply.text).get("moments", [])
    result = {"version": VERSION, "span": [start, end], "raw": raw, "model": reply.source,
              "usage": {"in": reply.tokens_in, "out": reply.tokens_out}}
    write_json(cache, result)
    return result


def watch(ctx: Ctx) -> dict:
    """Cut the stream into 15-minute chunks, let Gemini watch each, merge the answers into one ranked list
    and write the score sheet the judge step reads."""
    if not uses_gemini(ctx):
        ctx.report(100, "local signals are used, Gemini is not set up", force=True)
        return {"skipped": True, "reason": "no gemini"}
    from clipper.ai.providers import ProviderError
    n_best = min(30, max(1, int(ctx.top * 1.5)))
    sheet = ctx.read("scores.json") or {}
    if sheet.get("source") == "gemini" and sheet.get("top") == ctx.top and sheet.get("watch_version") == VERSION:
        ctx.report(100, "moments already found, skipped", force=True)
        return {"skipped": True}

    video = ctx.video_path()
    duration = float(duration_of(video))
    plan = mo.chunk_plan(duration)
    (ctx.auto / "watch").mkdir(exist_ok=True)
    system = SYSTEM % (PER_CHUNK, ctx.cfg.get("campaign_brief") or "none", ctx.learned())
    results, failed, done = {}, [], 0
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = {pool.submit(_watch_chunk, ctx, video, a, b, i, system): (i, a, b) for i, (a, b) in enumerate(plan)}
        for fut in as_completed(futures):
            i, a, b = futures[fut]
            try:
                results[i] = fut.result()
            except (ProviderError, subprocess.CalledProcessError, ValueError) as exc:
                failed.append(f"chunk {i + 1}: {exc}")
            done += 1
            ctx.report(100 * done / len(plan), f"watched {done} of {len(plan)} parts of the stream")
    if not results:
        raise RuntimeError("Gemini could not watch any part of the stream: " + "; ".join(failed)[:300])

    found = []
    for i, (a, b) in enumerate(plan):
        if i in results:
            found += mo.normalize(results[i]["raw"], a, b)
    words = (ctx.read("transcript.json") or {}).get("words", [])
    for m in found:
        m["start"], m["end"] = mo.snap_to_speech(m["start"], m["end"], words)
    top = mo.pick_top(found, n_best)
    rows = mo.to_score_rows(top, duration=duration)
    ctx.write("moments.json", {"version": VERSION, "all": found, "failed": failed})
    ctx.write("scores.json", {"version": VERSION, "watch_version": VERSION, "source": "gemini", "top": ctx.top,
                              "picked": [r["no"] for r in rows], "all": rows})
    usage = {"tokens_in": sum(r["usage"]["in"] for r in results.values()),
             "tokens_out": sum(r["usage"]["out"] for r in results.values())}
    ctx.report(100, f"{len(found)} moments found, kept the best {len(rows)}", force=True)
    return {"parts": len(plan), "parts_failed": len(failed), "moments": len(found), "picked": len(rows), **usage}
