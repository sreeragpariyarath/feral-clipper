"""What the reviewer liked and disliked, as short examples for the AI prompts.

Every clip the user approves or rejects is a lesson: the watch step and the clip check get a few recent
examples of each, so picks drift toward what this reviewer actually approves. Only titles, hooks and the
reviewer's reject reasons are used; nothing else about the clip leaves the machine.
"""
from __future__ import annotations

from sqlmodel import Session, select

from ..models import Clip

PER_SIDE = 6              # examples of each kind
REASONS = {               # what the Reject buttons offer (see frontend ClipActions)
    "story": "story scene or cutscene, needs context",
    "boring": "nothing happens",
    "hook": "hook does not match the video",
    "cut": "starts or ends badly",
    "audio": "bad or loud game audio",
    "other": "not good",
}


def _line(c: Clip) -> str:
    why = REASONS.get(getattr(c, "reject_reason", "") or "", "")
    title = (c.title or c.hook or "untitled").strip()
    return f"- \"{title}\" (hook: {c.hook or '-'})" + (f" — rejected because: {why}" if why else "")


def examples_text(session: Session, stream_id: str | None = None) -> str:
    """Plain-text block for a prompt, or '' while the reviewer has not decided on any clip yet."""
    rows = session.exec(select(Clip).where(Clip.deleted == False, Clip.decision != "pending")  # noqa: E712
                        .order_by(Clip.updated_at.desc())).all()
    liked = [c for c in rows if c.decision == "approved"][:PER_SIDE]
    disliked = [c for c in rows if c.decision == "rejected"][:PER_SIDE]
    if not liked and not disliked:
        return ""
    parts = ["The reviewer's recent decisions (learn from them):"]
    if liked:
        parts += ["APPROVED:", *(_line(c) for c in liked)]
    if disliked:
        parts += ["REJECTED:", *(_line(c) for c in disliked)]
    return "\n".join(parts)
