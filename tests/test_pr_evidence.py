"""Synthetic PRs and curator input, independent of the raw GitHub cache."""

from pathlib import Path

import pytest
from conftest import at

from simuser_prbench.models import Comment
from simuser_prbench.snapshot import build_snapshot
from simuser_prbench.spec import Spec, TaskSpec, resolve_ground_truth


def product_file(tmp_path: Path) -> Path:
    path = tmp_path / "widgets.toml"
    path.write_text(
        """url = "https://github.com/org/proj/pull/7"
proposition = "Adopt the new widget interface?"

[decision]
type = "product_taste"
options = ["support", "request_revision", "defer", "decline"]

[[tasks]]
participant = "dave"
evidence = "review:31"
vote = "request_revision"
"""
    )
    return path


def test_product_taste_is_valid_for_curation_only(tmp_path):
    path = product_file(tmp_path)
    spec = Spec.read(path)
    assert spec.rfc.id == "widgets"
    assert spec.decision.type == "product_taste"
    assert spec.tasks[0].vote == "request_revision"
    with pytest.raises(TypeError, match="product_taste.*grading"):
        Spec.load(path)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"decline"', '"support"'),
        ('vote = "request_revision"', 'vote = "yes"'),
        ("product_taste", "other"),
        ("review:31", "review:bad"),
        ("pull/7", "issues/7"),
    ],
)
def test_reject_inconsistent_product_specs(tmp_path, old, new):
    path = product_file(tmp_path)
    path.write_text(path.read_text().replace(old, new))
    with pytest.raises(ValueError):
        Spec.read(path)


@pytest.mark.parametrize("kind", ["review", "review_comment"])
def test_review_namespace_author_and_cutoff(thread, kind):
    thread.kind = "pull"
    review = Comment(
        id=2,
        author="dave",
        created_at=at(3),
        updated_at=at(3),
        body="Review text",
        kind=kind,
        url="https://github.com/org/proj/pull/7#review-2",
    )
    thread.comments.append(review)
    task = TaskSpec(participant="DAVE", evidence=f"{kind}:2", vote="abstain")
    gt = resolve_ground_truth(task, thread)
    assert (gt.signal, gt.cutoff, gt.vote) == (kind, at(3), "abstain")
    assert (gt.reasoning, gt.reasoning_url) == (review.body, review.url)
    assert review not in build_snapshot(thread, gt.cutoff, task.participant).thread.comments
    with pytest.raises(ValueError, match="dave"):
        resolve_ground_truth(task.model_copy(update={"participant": "carol"}), thread)
    review.updated_at = at(4)
    with pytest.raises(ValueError, match="edited"):
        resolve_ground_truth(task, thread)


def test_a_comment_cannot_stand_in_for_a_review(thread):
    task = TaskSpec(participant="carol", evidence="review:2", vote="no")
    with pytest.raises(ValueError, match="pull request"):
        resolve_ground_truth(task, thread)
    thread.kind = "pull"
    with pytest.raises(ValueError, match="review:2"):
        resolve_ground_truth(task, thread)


def test_review_ballot_is_executable(tmp_path, thread):
    path = tmp_path / "ballot.toml"
    path.write_text(
        'url="https://github.com/org/proj/pull/7"\nproposition="Adopt widgets?"\n'
        '[[tasks]]\nparticipant="dave"\nevidence="review:3"\nvote="yes"\n'
    )
    spec = Spec.load(path)
    thread.kind = "pull"
    thread.comment(3).kind = "review"
    assert resolve_ground_truth(spec.task("dave"), thread).signal == "review"


def test_unsupported_snapshot_override_is_visible(tmp_path):
    path = product_file(tmp_path)
    path.write_text(path.read_text() + '\n[snapshot]\ncutoff_mode="opened"\n')
    with pytest.raises(ValueError, match="Snapshot overrides"):
        Spec.read(path)
