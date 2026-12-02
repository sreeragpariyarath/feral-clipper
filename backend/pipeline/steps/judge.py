"""Step: Claude rates each picked candidate and writes the title and hook. Skipped clips are marked."""

from clipper.common import read_json, write_json

from ..context import Ctx
from ._common import window_words


def _check_with_gemini(ctx: Ctx, r: dict, clip_dir, words: list[dict], win_words: list[dict], learned: str) -> dict:
    """Gemini watches the cut clip. A failed call keeps the first-pass numbers but marks the clip unchecked,
    so it is skipped rather than rendered unseen."""
    from clipper.ai.clip_check import check_clip, cut_for_check
    from clipper.ai.providers import ProviderError
    from clipper.detect.moments import snap_to_speech
    start, length = r["start"], r["end"] - r["start"]
    probe = clip_dir / "check.mp4"
    try:
        cut_for_check(ctx.video_path(), start, length, probe)
        j = check_clip(probe, r, win_words, length, ctx.cfg, ctx.cfg.get("campaign_brief"), learned)
    except (ProviderError, ValueError, OSError) as exc:
        return {"standalone": False, "score": 0, "category": "other", "start_s": 0, "end_s": length, "hook_text": "",
                "title": "", "emphasize": [], "payoff_text": "", "reasons": f"Gemini check failed: {exc}",
                "violations": ["not checked"], "needs_context": False, "source": "gemini-error"}
    finally:
        probe.unlink(missing_ok=True)
    a, b = snap_to_speech(start + j["start_s"], start + j["end_s"], words)     # never cut a sentence in half
    j["start_s"], j["end_s"] = round(max(0.0, a - start), 2), round(min(length, b - start), 2)
    return j


def judge(ctx: Ctx) -> dict:
    """Claude rates each picked candidate and writes the title and hook. Skipped clips are marked."""
    from clipper.ai.judge import has_payoff
    from clipper.ai.judge import judge as run_judge
    sheet = ctx.read("scores.json") or {}
    words = (ctx.read("transcript.json") or {}).get("words", [])
    picked = [r for r in sheet.get("all", []) if r["no"] in sheet.get("picked", [])]
    channel = ctx.session_meta().get("channel", "")
    tokens_in = tokens_out = judged = rejected = 0
    source = ""
    gemini = sheet.get("source") == "gemini"
    learned = ctx.learned() if gemini else ""
    for i, r in enumerate(picked):
        clip_dir = ctx.folder / "clips" / r["no"]
        clip_dir.mkdir(parents=True, exist_ok=True)
        win_words = window_words(words, r["start"], r["end"])
        cand = {"id": int(r["no"]), "peak_t": r["peak"], "win_start": r["start"], "win_end": r["end"],
                "h_score": r["final"], "signals": {"monitor": True, "hook": r["hook"].get("hook_line", "")},
                "chat_top": {}, "chat_samples": [],
                "scan": r.get("visual", {}).get("seen") or None}
        write_json(clip_dir / "candidate.json", cand)
        write_json(clip_dir / "transcript.json", {"words": win_words})
        if (clip_dir / "judge.json").exists():
            continue                                # judged on an earlier run
        if gemini:
            j = _check_with_gemini(ctx, r, clip_dir, words, win_words, learned)
            j["final_score"] = round(min(1.0, 0.35 * cand["h_score"] + 0.65 * j["score"] / 10), 3)
        else:
            j = run_judge(cand, win_words, r["end"] - r["start"], ctx.cfg, channel, clip_dir,
                          brief=ctx.cfg.get("campaign_brief"))
            j["final_score"] = round(min(1.0, 0.4 * cand["h_score"] + 0.6 * j["score"] / 10), 3)
        write_json(clip_dir / "judge.json", j)
        usage = j.get("usage") or {}
        tokens_in += usage.get("in", 0)
        tokens_out += usage.get("out", 0)
        source = j.get("source", source)
        judged += 1
        if not has_payoff(j):
            j["violations"] = [*j.get("violations", []), "no payoff at the end"]
            write_json(clip_dir / "judge.json", j)
        if (not j.get("standalone", True)) or j.get("violations") or j["final_score"] < ctx.cfg["decide"]["render_min"]:
            write_json(clip_dir / "status.json", {"status": "skipped", "final": j["final_score"]})
            rejected += 1
        ctx.report(100 * (i + 1) / max(1, len(picked)), f"judged {i + 1} of {len(picked)}: {j.get('title') or '-'}")
    return {"judged": judged, "rejected": rejected, "tokens_in": tokens_in, "tokens_out": tokens_out, "source": source}
