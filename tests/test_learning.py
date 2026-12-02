"""Reject reasons and the reviewer-examples text that the Gemini prompts receive."""
from backend.models import Clip
from backend.schemas import ClipPatch
from backend.services import clips, learning

from test_services import _clip


def test_reason_is_kept_only_while_rejected(session, vod_dir):
    c = _clip(session, vod_dir)
    c = clips.review(session, c, ClipPatch(decision="rejected", reject_reason="story"))
    assert c.reject_reason == "story" and clips.to_out(c).reject_reason == "story"
    assert '"reject_reason": "story"' in (vod_dir / "s1" / "clips" / "901" / "review.json").read_text(encoding="utf-8")
    c = clips.review(session, c, ClipPatch(reject_reason="boring"))          # change the reason, still rejected
    assert c.reject_reason == "boring"
    c = clips.review(session, c, ClipPatch(decision="approved"))             # changed their mind
    assert c.reject_reason == ""


def test_examples_text_lists_both_sides_with_reasons(session, vod_dir):
    assert learning.examples_text(session) == ""                              # nothing decided yet
    good, bad = _clip(session, vod_dir, "801"), _clip(session, vod_dir, "802")
    good.title, good.hook = "Plane loop", "Should I do a loop?"
    bad.title, bad.hook = "Cops at the house", "The cops are here"
    session.add_all([good, bad])
    session.commit()
    clips.review(session, good, ClipPatch(decision="approved"))
    clips.review(session, bad, ClipPatch(decision="rejected", reject_reason="story"))
    text = learning.examples_text(session)
    assert "APPROVED:" in text and "Plane loop" in text
    assert "REJECTED:" in text and "Cops at the house" in text and "story scene or cutscene" in text


def test_examples_ignore_pending_and_trashed_clips(session, vod_dir):
    pending = _clip(session, vod_dir, "803")
    gone = _clip(session, vod_dir, "804")
    gone.decision, gone.deleted = "rejected", True
    session.add(gone)
    session.commit()
    assert learning.examples_text(session) == ""
    assert isinstance(pending, Clip)
