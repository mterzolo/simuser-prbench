"""Standalone replay tests against the checked-in distribution example."""

import importlib.util
from pathlib import Path

import pytest

script = Path(__file__).resolve().parents[1] / "scripts" / "replay.py"
spec = importlib.util.spec_from_file_location("replay", script)
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


def test_workers_and_verifier(tmp_path):
    report = replay.replay(tmp_path)
    arms = report["arms"]
    assert len(arms["topdown"]) == 1
    assert arms["topdown"][0]["answer"]["votes"] == {"yes": 2, "no": 2, "abstain": 1}
    assert arms["topdown"][0]["scores"]["reward"] == pytest.approx(0.8)
    assert [row["scores"]["reward"] for row in arms["bottomup"]] == pytest.approx([0.2, 0.4, 0.6, 0.6, 0.6])
    assert arms["bottomup"][-1]["scores"]["individual_accuracy"] == 0
    assert "NO MODEL" in (tmp_path / "index.html").read_text()
    assert (tmp_path / "results.json").is_file()


def test_live_read_fails_closed(monkeypatch):
    monkeypatch.setattr(replay, "read_forge", lambda path: {"number": 16705, "state": "closed", "comments": 0})
    with pytest.raises(ValueError, match="issue state"):
        replay.worker({"gitea": True})


def test_live_read_checks_commit(monkeypatch):
    seen = []

    def get(path):
        seen.append(path)
        if path.startswith("issues/"):
            return {"number": 16705, "state": "open", "comments": 0}
        return {"commit": {"id": "expected"}}

    monkeypatch.setattr(replay, "read_forge", get)
    job = {"seed": 39, "gitea": True, "arm": "bottomup", "step": "role", "commit": "wrong"}
    with pytest.raises(ValueError, match="revision"):
        replay.worker(job)
    assert seen == ["issues/16705", "branches/main"]


def test_exploration_uses_git_and_passes_context(tmp_path, monkeypatch):
    import yaml

    repo = tmp_path / "repo"
    repo.mkdir()
    replay.git(repo, "init", "-q")
    src = repo / "sklearn/svm"
    src.mkdir(parents=True)
    (src / "_classes.py").write_text("class SVC(Base):\n    def __init__(self, C=1):\n        self.C = C\n")
    replay.git(repo, "add", "sklearn")
    replay.git(repo, "-c", "user.name=role", "-c", "user.email=role@example.invalid", "commit", "-qm", "Implement SVC")
    sha = replay.git(repo, "rev-parse", "HEAD").strip()
    seed = replay.ROOT / "tasks/sklearn-16705.topdown/environment/forge/seed/dump/scikit-learn/scikit-learn"
    issues = yaml.safe_load((seed / "issue.yml").read_text())
    discussion = yaml.safe_load((seed / "comments/11170.yml").read_text())
    records = {
        f"issues/{i['number']}": {
            "number": i["number"],
            "state": i["state"],
            "comments": 0,
            "title": i["title"],
            "body": i["content"],
        }
        for i in issues
    }
    records["branches/main"] = {"commit": {"id": sha}}
    records["issues/11170/comments?limit=50"] = [
        {"id": c["index"], "created_at": c["created"], "body": c["content"], "user": {"login": c["poster_name"]}}
        for c in discussion
    ]
    monkeypatch.setattr(replay, "read_forge", records.__getitem__)
    job = {
        "gitea": True,
        "step": "role",
        "roles": ["role"],
        "arm": "bottomup",
        "seed": 39,
        "repo": str(repo),
        "commit": sha,
        "instruction": "Read the proposal",
        "cutoff": "2020-03-17T01:38:16Z",
    }
    result = replay.worker(job)
    assert result["answer"]["vote"] in replay.OPTIONS
    trace = {row["tool"]: row for row in result["trace"]}
    assert "C=1" in trace["git show"]["signature"]
    assert "Implement SVC" in trace["git log --author"]["commits"]["role"][0]
    assert result == replay.worker(job)
    records["issues/16705"]["body"] += " more context"
    assert replay.worker(job)["input_sha256"] != result["input_sha256"]
    records["issues/11170/comments?limit=50"][0]["created_at"] = job["cutoff"]
    with pytest.raises(ValueError, match="cutoff"):
        replay.worker(job)
