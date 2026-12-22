"""Issues are logged on a task instead of dropping it
(docs/design/0011-log-task-issues-instead-of-dropping-tasks.md)."""

import tomllib
from pathlib import Path

import pytest
from conftest import at
from typer.testing import CliRunner

from simuser_prbench import cli
from simuser_prbench.issues import Issue, issue_types, task_issues
from simuser_prbench.leakcheck import Finding, check_task
from simuser_prbench.models import Comment
from simuser_prbench.spec import Spec
from simuser_prbench.taskgen import Arms, Builder, LeakError
from simuser_prbench.tiers import TierResult

QUOTED = "the maintenance burden of widgets is far too high for this small team"
SPEC = """
url = "https://github.com/org/proj/issues/7"
proposition = "Add widgets."

[[tasks]]
participant = "erin"
evidence = "comment:4"
vote = "yes"

[[tasks]]
participant = "Gina"
evidence = "comment:8"
vote = "no"

[[tasks]]
participant = "alice"
evidence = "comment:9"
vote = "yes"
"""


class FakeGitHub:
    """The GitHub calls a build makes, answered from one in-memory thread."""

    def __init__(self, thread):
        self.thread = thread

    def fetch_thread(self, repo, number, with_reactions=True):
        return self.thread

    def issue_exists(self, repo, number):
        return False

    def commit_before(self, repo, before, branch=None):
        return {"sha": "a" * 40, "date": "2023-12-31T00:00:00Z", "branch": "main"}

    def get(self, path):
        return {"description": "", "color": "ededed"}


@pytest.fixture
def leaky(thread):
    """`thread` before its close, where Gina's vote quotes bob, and alice, who opened the thread, votes last."""
    bob, *rest = [c for c in thread.comments if c.created_at < at(5)]
    bob = bob.model_copy(update={"body": f"I worry that {QUOTED}.", "edits": [], "updated_at": bob.created_at})
    votes = [
        Comment(id=8, author="Gina", created_at=at(4.2), updated_at=at(4.2), body=f"-1. As bob says, {QUOTED}."),
        Comment(id=9, author="alice", created_at=at(4.4), updated_at=at(4.4), body="+1 from me."),
    ]
    open_state = {"timeline": [], "final_state": "open", "final_state_reason": None, "closed_at": None}
    return thread.model_copy(update={"comments": [bob, *rest, *votes], **open_state, "closed_by": None})


@pytest.fixture
def spec_path(tmp_path) -> Path:
    path = tmp_path / "proj-7.toml"
    path.write_text(SPEC)
    return path


def _meta(task_dir: Path) -> dict:
    return tomllib.loads((task_dir / "task.toml").read_text())["metadata"]


LEAK = {"type": "leak", "check": "verbatim", "participant": "Gina"}
HEAVY = {"type": "heavy", "check": "deliberation_tier", "participant": "alice"}


def test_build_keeps_and_labels_every_task(leaky, spec_path, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_gh", lambda data_dir: FakeGitHub(leaky))
    out = tmp_path / "out"
    res = CliRunner().invoke(cli.app, ["build", str(spec_path), "-o", str(out)])
    assert res.exit_code == 0, res.output
    metas = {p.name: _meta(p) for p in out.iterdir() if p.is_dir()}
    assert {name: m["issues"] for name, m in metas.items()} == {
        "proj-7__erin": [],
        "proj-7__gina": [LEAK],
        "proj-7__alice": [HEAVY],
        "proj-7.topdown": [HEAVY, LEAK],
        "proj-7.bottomup": [HEAVY, LEAK],
    }
    assert metas["proj-7.topdown"]["issue_types"] == ["heavy", "leak"]
    assert metas["proj-7__erin"]["issue_types"] == []
    assert "proj-7__gina" in (out / "dataset.toml").read_text()
    assert "`leak` (verbatim, @Gina)" in (out / "proj-7.topdown" / "README.md").read_text()


def test_scrubbed_task_logs_the_real_login(leaky, spec_path, tmp_path):
    builder = Builder(Spec.load(spec_path), FakeGitHub(leaky))
    res = builder.build_distribution("bottomup", Arms(scrub=True), tmp_path / "out")
    assert LEAK in _meta(res.task_dir)["issues"]


def test_a_credential_still_blocks(leaky, spec_path, tmp_path):
    leaky.comments[0].body += "\ntoken: abcdefghijklmnopqrstuvwxyz"
    builder = Builder(Spec.load(spec_path), FakeGitHub(leaky))
    with pytest.raises(LeakError, match="secret"):
        builder.build_task(builder.spec.tasks[0], Arms(), tmp_path / "out")


def test_issue_types_and_deduplication():
    findings = [
        Finding(level="error", check="verbatim", file="a", detail="x", participant="alias-1"),
        Finding(level="error", check="verbatim", file="b", detail="y", participant="alias-1"),
        Finding(level="error", check="unscrubbed", file="a", detail="z"),
    ]
    tiers = {"Gina": TierResult(tier="light", own_comments=1, own_chars=5, mentioned_by_others=0)}
    issues = task_issues(findings, tiers, {"alias-1": "Gina"})
    assert issues == [
        Issue(type="leak", check="verbatim", participant="Gina"),
        Issue(type="other", check="unscrubbed"),
    ]
    assert issue_types(issues) == ["leak", "other"]


def test_verbatim_names_the_participant_it_matched(tmp_path):
    (tmp_path / "instruction.md").write_text(QUOTED)
    findings = check_task(tmp_path, at(5), ["erin", "Gina"], ["Agreed with the proposal.", QUOTED], 7)
    assert [(f.check, f.participant) for f in findings] == [("verbatim", "Gina")]


def test_a_vote_row_names_its_voter(tmp_path):
    (tmp_path / "instruction.md").write_text("| gina | ✓ | |\n| zed | ✓ | |\n")
    findings = check_task(tmp_path, at(5), ["erin", "Gina"], [None, None], 0, vote_rows=True)
    assert [(f.check, f.participant) for f in findings] == [("participant_vote", "gina")]
    issues = task_issues(findings, {}, {"erin": "erin", "gina": "Gina"})
    assert issues == [Issue(type="leak", check="participant_vote", participant="Gina")]


def test_verbatim_without_a_participant(tmp_path):
    """A collective task has a real text and no participant."""
    (tmp_path / "instruction.md").write_text(QUOTED)
    findings = check_task(tmp_path, at(5), [], QUOTED, 7)
    assert [(f.check, f.participant) for f in findings] == [("verbatim", None)]
