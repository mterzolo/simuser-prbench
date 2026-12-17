from conftest import at

from simuser_prbench.models import Comment, TimelineEvent
from simuser_prbench.scrub import Scrubber
from simuser_prbench.snapshot import build_snapshot


def _with_refs(thread):
    body = (
        "As @carol said in #123 and org/proj#456 (https://github.com/org/proj/pull/789#discussion_r1), "
        "see also other/lib#123, step #2, mail carol@example.com, and carol's fork github.com/carol/proj.\n"
        "```python\n@property\ndef f(self):  # see #123\n```\n"
        "Inline `@dataclass` stays."
    )
    c = Comment(id=99, author="dave", created_at=at(4.5), updated_at=at(4.5), body=body)
    return thread.model_copy(update={"comments": [*thread.comments, c]})


def test_aliases_are_stable_and_numbers_remapped(thread):
    t = _with_refs(thread)
    s1 = Scrubber.for_threads("rfc-1", "org/proj", [t])
    s2 = Scrubber.for_threads("rfc-1", "org/proj", [t])
    assert s1.handles == s2.handles and s1.numbers == s2.numbers  # deterministic
    assert s1.handle("Carol") == s1.handle("carol") and s1.handle("carol").startswith("user-")
    assert set(s1.numbers) == {7, 123, 456, 789}
    assert not set(s1.numbers.values()) & set(s1.numbers)  # new numbers are never original ones
    assert Scrubber.for_threads("rfc-2", "org/proj", [t]).handle("carol") != s1.handle("carol")


def test_text_rewrites_refs_and_handles_but_not_code(thread):
    t = _with_refs(thread)
    s = Scrubber.for_threads("rfc-1", "org/proj", [t])
    out = s.text(t.comments[-1].body)
    carol, n = s.handle("carol"), s.numbers
    assert f"As @{carol} said in #{n[123]} and org/proj#{n[456]}" in out
    assert f"https://github.com/org/proj/pull/{n[789]})" in out  # fragment dropped
    assert "other/lib#123" in out  # other repositories are kept
    assert "step #2" in out  # ordinals below 100 are kept
    assert "carol@example.com".replace("carol", carol) in out  # bare handle replaced, email shape kept
    assert f"github.com/{carol}/proj" in out
    assert "@property" in out and "# see #123" in out and "`@dataclass`" in out  # code untouched
    assert s.residue(out) == []
    assert s.residue("thanks @carol, see #123") == ["handle carol", "#123"]


def test_snapshot_scrub_covers_authors_reactions_and_thread(thread):
    xref = TimelineEvent(
        event="cross-referenced",
        actor="bob",
        created_at=at(2.5),
        source_repo="carol/fork",
        source_number=3,
        source_url="https://github.com/carol/fork/pull/3",
        source_title="Fix",
    )
    thread = thread.model_copy(update={"timeline": [*thread.timeline, xref]})
    s = Scrubber.for_threads("rfc-1", "org/proj", [thread])
    snap = s.snapshot(build_snapshot(thread, at(5), "carol"))
    t = snap.thread
    assert t.number == s.numbers[7] and t.url.endswith(f"/issues/{s.numbers[7]}")
    assert t.author == s.handle("alice") and t.author_id is None
    people = {c.author for c in t.comments} | {r.user for c in t.comments for r in c.reactions}
    people |= {r.user for r in t.body_reactions} | {e.actor for e in t.timeline if e.actor}
    assert all(p.startswith("user-") for p in people), people
    assert snap.participant == s.handle("carol")
    ev = next(e for e in t.timeline if e.event == "cross-referenced")
    assert ev.source_repo == f"{s.handle('carol')}/fork" and s.handle("carol") in ev.source_url


def test_shas_in_text_are_replaced_consistently():
    from simuser_prbench.scrubtext import TextScrubber

    s = TextScrubber("rfc-1", "org/proj")
    full = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
    out = s.text(f"Fixed in {full[:9]} (https://github.com/org/proj/commit/{full}); see `{full[:7]}`. deadbeef stays.")
    assert full[:7] not in out and "deadbeef stays" in out
    new = s.sha(full)
    assert len(new) == 40 and f"/commit/{new})" in out and new[:9] in out
    s.shas[full] = "f" * 40  # a commit rewritten in the image takes precedence
    assert s.text(f"Revert {full[:9]}") == f"Revert {'f' * 9}"
