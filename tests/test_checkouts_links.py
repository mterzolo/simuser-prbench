"""Checkouts on the branch's first-parent line, and the threads an RFC links to
(docs/design/0013-checkouts-and-linked-threads.md). No network: git runs on a local repository."""

import os
import subprocess
from datetime import UTC, datetime

import pytest
from conftest import at

from simuser_prbench.github import CacheMiss, GitHub, GitHubError
from simuser_prbench.models import Thread
from simuser_prbench.spec import Spec
from simuser_prbench.taskgen import Arms, Builder, _link_patterns


def test_link_patterns_find_same_repo_references_only():
    text = (
        "see #87 and haskell/clc#114, https://github.com/haskell/clc/issues/307#issuecomment-1, "
        "https://github.com/haskell/clc/pull/12 but not ghc/ghc#22043, &#123;, issue#9 or "
        "https://github.com/other/repo/pull/5"
    )
    found = sorted({int(m) for p in _link_patterns("haskell/clc") for m in p.findall(text)})
    assert found == [12, 87, 114, 307]


def test_issue_exists_caches_a_missing_number(tmp_path, monkeypatch):
    gh = GitHub(tmp_path)

    def missing(path, paginate=False):
        raise GitHubError(f"gh api {path} failed: gh: Not Found (HTTP 404)")

    monkeypatch.setattr(gh, "get", missing)
    assert gh.issue_exists("org/proj", 9) is False
    offline = GitHub(tmp_path, offline=True)
    assert offline.issue_exists("org/proj", 9) is False  # answered from the cache
    with pytest.raises(CacheMiss):
        offline.issue_exists("org/proj", 10)


def _git(repo, *args, date=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t"}
    env["GIT_COMMITTER_EMAIL"] = "t@t"
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True, text=True)


def test_commit_before_follows_the_first_parent_line(tmp_path, monkeypatch):
    """A foreign history merged in later has a commit dated just before the cutoff. The date filter
    would pick it; the branch's own line at the cutoff is `main-2`."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "main-1", date="2024-01-01T00:00:00Z")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "main-2", date="2024-01-02T00:00:00Z")
    _git(repo, "checkout", "-q", "--orphan", "foreign")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "foreign-1", date="2024-01-04T00:00:00Z")
    _git(repo, "checkout", "-q", "main")
    _git(
        repo, "merge", "-q", "--allow-unrelated-histories", "-m", "merge foreign", "foreign",
        date="2024-02-01T00:00:00Z",
    )  # fmt: skip
    main_2 = _git(repo, "rev-parse", "main~1").stdout.strip()

    gh = GitHub(tmp_path / "cache")
    monkeypatch.setattr(gh, "_history", lambda r, b: ["git", "-C", str(repo)])
    c = gh.commit_before("org/proj", datetime(2024, 1, 5, tzinfo=UTC), branch="main")
    assert (c["sha"], c["date"], c["message"], c["branch"]) == (main_2, "2024-01-02T00:00:00Z", "main-2", "main")
    # Builds read the cached answer offline.
    offline = GitHub(tmp_path / "cache", offline=True)
    assert offline.commit_before("org/proj", datetime(2024, 1, 5, tzinfo=UTC), branch="main") == c
    with pytest.raises(CacheMiss):
        offline.commit_before("org/proj", datetime(2024, 1, 6, tzinfo=UTC), branch="main")


SPEC = """
url = "https://github.com/org/proj/issues/7"
proposition = "Add widgets."

[[tasks]]
participant = "erin"
evidence = "comment:4"
vote = "yes"
"""


def _linked(number: int, opened: datetime) -> Thread:
    return Thread(
        source="github",
        repo="org/proj",
        number=number,
        kind="pull" if number == 3 else "issue",
        url=f"https://github.com/org/proj/issues/{number}",
        title=f"Thread {number}",
        author="zoe",
        created_at=opened,
        body=f"Body of {number}.",
        final_state="open",
    )


def test_linked_threads_are_mirrored_and_named(thread, tmp_path):
    """Dave (day 3, before erin's day-4 cutoff) links #3, #9 (does not exist) and #12 (opened after the
    cutoff); frank (day 6, after it) links #20. Only #3 is mirrored."""
    thread.comments[2].body += " See #3, #9 and https://github.com/org/proj/issues/12, and other/x#5."
    thread.comments[-1].body += " Also #20."
    others = {3: _linked(3, at(0.5)), 12: _linked(12, at(4.5)), 20: _linked(20, at(0.5))}

    class Source:
        def fetch_thread(self, repo, number, with_reactions=True):
            return thread if number == 7 else others[number]

        def issue_exists(self, repo, number):
            return number != 9

        def commit_before(self, repo, before, branch=None):
            return {"sha": "a" * 40, "date": "2023-12-31T00:00:00Z", "branch": "main"}

        def get(self, path):
            return {"description": "", "color": "ededed"}

    spec_path = tmp_path / "proj-7.toml"
    spec_path.write_text(SPEC)
    spec = Spec.load(spec_path)
    builder = Builder(spec, Source())
    cutoff = builder.ground_truth(spec.tasks[0]).cutoff
    assert builder.linked_numbers(cutoff) == [3, 12]
    assert [t.number for t in builder.related_threads(cutoff)] == [3]

    res = builder.build_task(spec.tasks[0], Arms(), tmp_path / "out", allow_errors=True)
    task_dir = getattr(res, "task_dir", None) or tmp_path / "out" / "proj-7__erin"
    instruction = (task_dir / "instruction.md").read_text()
    assert "this issue with the issues and pull requests it links to (#3)" in instruction
    assert "No other issue or pull request is mirrored." in instruction
    assert "Related threads mirrored: #3" in (task_dir / "README.md").read_text()
