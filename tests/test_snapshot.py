from conftest import at

from simuser_prbench.snapshot import build_snapshot, reaction_summary, redact_quotes


def test_cut_removes_everything_at_or_after_cutoff(thread):
    snap = build_snapshot(thread, at(5), "carol")
    ids = [c.id for c in snap.thread.comments]
    assert 5 not in ids and 6 not in ids  # the decision itself and everything after
    assert all(ev.created_at < at(5) for ev in snap.thread.timeline)
    assert snap.thread.final_state == "open" and snap.thread.closed_at is None
    assert snap.thread.final_labels == ["RFC"]  # "wontfix" was applied at the cutoff


def test_participant_comments_and_reactions_removed(thread):
    snap = build_snapshot(thread, at(5), "carol")
    assert all(c.author != "carol" for c in snap.thread.comments)
    assert all(r.user != "carol" for r in snap.thread.body_reactions)
    assert all(r.user != "carol" for c in snap.thread.comments for r in c.reactions)
    kinds = snap.counts()
    assert kinds["participant_comment"] == 1
    assert kinds["participant_reaction"] == 2


def test_replies_dropped_and_quotes_redacted(thread):
    snap = build_snapshot(thread, at(5), "carol")
    assert 3 not in [c.id for c in snap.thread.comments]  # dave @-mentions carol after her comment
    # The same comment, were it not a reply, would have carol's quote redacted.
    dave, n = redact_quotes(thread.comment(3).body, [thread.comment(2).body])
    assert n == 1
    assert "maintenance burden" not in dave
    assert "[quoted text removed]" in dave


def test_quotes_of_others_are_kept(thread):
    snap = build_snapshot(thread, at(5), "carol")
    erin = next(c for c in snap.thread.comments if c.id == 4)
    assert "> We should add widgets" in erin.body


def test_text_restored_from_edit_history(thread):
    snap = build_snapshot(thread, at(5), "carol")
    bob = next(c for c in snap.thread.comments if c.id == 1)
    assert "changed my mind" not in bob.body
    assert bob.updated_at == bob.created_at  # no "edited" marker leaks through


def test_reaction_counts_recomputed(thread):
    snap = build_snapshot(thread, at(5), "carol")
    assert reaction_summary(snap.thread.body_reactions) == {"+1": 1}  # zed's day-8 +1 and carol's -1 are gone
    erin = next(c for c in snap.thread.comments if c.id == 4)
    assert [r.user for r in erin.reactions] == ["bob"]


def test_no_participant_mode_only_cuts_time(thread):
    snap = build_snapshot(thread, at(5), participant=None)
    assert [c.id for c in snap.thread.comments] == [1, 2, 3, 4]


def test_redact_quotes_ignores_short_or_unrelated():
    text = "> ok\n\nfine\n> something else entirely here"
    out, n = redact_quotes(text, ["a completely different sentence that is long"])
    assert n == 0 and out == text
