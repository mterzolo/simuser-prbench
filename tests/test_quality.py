"""Gold and silver labels on specs (docs/design/0007-gold-and-silver-labels.md)."""

from pathlib import Path

import pytest

from simuser_prbench.spec import Spec

HEAD = 'url = "https://github.com/org/proj/issues/1"\nproposition = "p"\n'
TASK = '\n[[tasks]]\nparticipant = "alice"\nevidence = "comment:5"\nvote = "yes"\n'
REVIEW = '\n[review]\nby = "a-reviewer"\ndate = 2026-12-18\n'


def _load(tmp_path: Path, body: str) -> Spec:
    p = tmp_path / "x-1.toml"
    p.write_text(HEAD + body + TASK)
    return Spec.load(p)


def test_specs_are_silver_unless_promoted(tmp_path):
    spec = _load(tmp_path, "")
    assert (spec.quality, spec.review) == ("silver", None)


def test_gold_needs_a_review(tmp_path):
    with pytest.raises(ValueError, match="needs a \\[review\\]"):
        _load(tmp_path, 'quality = "gold"\n')
    spec = _load(tmp_path, 'quality = "gold"\n' + REVIEW)
    assert spec.review.by == "a-reviewer" and str(spec.review.date) == "2026-12-18"


def test_a_review_on_a_silver_spec_is_refused(tmp_path):
    with pytest.raises(ValueError, match="promotes the spec"):
        _load(tmp_path, REVIEW)


def test_a_review_names_its_reviewer_and_nothing_else(tmp_path):
    with pytest.raises(ValueError):
        _load(tmp_path, 'quality = "gold"\n' + REVIEW.replace('by = "a-reviewer"', 'by = ""'))
    with pytest.raises(ValueError):
        _load(tmp_path, 'quality = "gold"\n' + REVIEW + 'basis = "trials"\n')


def test_silver_tasks_are_not_committed():
    """silver/ is built locally and gitignored; tasks/ (gold) is committed (0009)."""
    lines = (Path(__file__).parent.parent / ".gitignore").read_text().splitlines()
    assert "silver/" in lines
    assert not any(line.strip("/") == "tasks" for line in lines)
