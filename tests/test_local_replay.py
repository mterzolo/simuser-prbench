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
    job["commit"] = "expected"
    assert replay.worker(job)["vote"] in replay.OPTIONS
    assert seen == ["issues/16705", "branches/main"] * 2
