import hashlib
import json
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from simuser_prbench import cli, leakcheck
from simuser_prbench.github import GitHub
from simuser_prbench.models import Edit, TimelineEvent
from simuser_prbench.snapshot import collective_snapshot
from simuser_prbench.spec import Spec

FIXTURE = Path(__file__).parent / "fixtures/product-decision.toml"
LABELS = ("support", "major_revision", "defer", "decline")


@pytest.mark.parametrize("outcome", ["yes", "no", "abstain", "request_revision", "unknown"])
def test_reject_other_labels(tmp_path, outcome):
    spec = tmp_path / "case.toml"
    spec.write_text(FIXTURE.read_text().replace('"decline"', json.dumps(outcome)))
    with pytest.raises(ValueError):
        Spec.load(spec)


@pytest.mark.parametrize("field", ['cutoff = "2024-01-01"', 'participant = "bob"', "tasks = []"])
def test_reject_overrides(tmp_path, field):
    spec = tmp_path / "case.toml"
    spec.write_text(field + "\n" + FIXTURE.read_text())
    with pytest.raises(ValueError):
        Spec.load(spec)


def test_unrecoverable_opening(thread):
    thread.body_edits = [Edit(edited_at=thread.comments[-1].created_at, body="later text")]
    with pytest.raises(ValueError, match="original proposal"):
        collective_snapshot(thread, thread.created_at, opening=True)


@pytest.mark.parametrize(
    "variant", ["empty", "missing", "nonempty", "wrong_revision", "later", "wrong_action", "tampered"]
)
def test_archived_empty_body(tmp_path, thread, variant):
    pr = {
        "number": thread.number,
        "html_url": thread.url,
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-01-01T00:00:00Z",
        "base": {"sha": "a" * 40},
        "head": {"sha": "b" * 40},
        "body": None,
    }
    if variant == "missing":
        del pr["body"]
    if variant == "nonempty":
        pr["body"] = "present at opening"
    if variant == "wrong_revision":
        pr["head"]["sha"] = "c" * 40
    if variant == "later":
        pr["updated_at"] = "2024-01-01T00:00:01Z"
    payload = {
        "number": thread.number,
        "action": "edited" if variant == "wrong_action" else "opened",
        "pull_request": pr,
    }
    line = json.dumps({"type": "PullRequestEvent", "repo": {"name": thread.repo}, "payload": payload}).encode()
    digest = hashlib.sha256(line).hexdigest()
    gh = GitHub(tmp_path, offline=True)
    gh._cache_path(f"gharchive-opening/{digest}").write_bytes(line + (b" " if variant == "tampered" else b""))
    if variant == "empty":
        gh.verify_empty_opening(thread, "a" * 40, "b" * 40, digest)
    else:
        with pytest.raises(ValueError, match="digest mismatch|does not verify"):
            gh.verify_empty_opening(thread, "a" * 40, "b" * 40, digest)


@pytest.mark.parametrize("outcome", LABELS)
def test_collective_cli_and_score(tmp_path, monkeypatch, thread, outcome):
    other = thread.model_copy(deep=True)
    other.number = 3
    other.created_at = thread.created_at.replace(year=2023)
    other.body = "Earlier project context."
    later = thread.model_copy(update={"number": 8, "created_at": thread.comments[-1].created_at})
    thread.comments[0].created_at = thread.created_at
    thread.body_reactions[0].created_at = thread.created_at
    thread.body_edits = [
        Edit(edited_at=thread.created_at, body=thread.body),
        Edit(edited_at=thread.comments[-1].created_at, body="Outcome in edited text"),
    ]
    thread.body = "Outcome in edited text"
    thread.timeline.append(
        TimelineEvent(event="renamed", created_at=thread.comments[-1].created_at, previous_title=thread.title)
    )
    thread.title = "Outcome in edited title"

    class Source:
        def fetch_thread(self, repo, number, with_reactions=True):
            return {7: thread, 3: other, 8: later}[number]

        def issue_exists(self, repo, number):
            return False

        def get(self, path):
            return {"description": "Modern repository description"}

        def commit_before(self, repo, cutoff, branch=None):
            assert cutoff == thread.created_at
            return {"branch": "main", "sha": "a" * 40, "date": "2023-12-31T00:00:00Z"}

    monkeypatch.setattr(cli, "_gh", lambda *a, **kw: Source())
    spec = tmp_path / "product-decision.toml"
    spec.write_text(
        FIXTURE.read_text().replace('"decline"', json.dumps(outcome)).replace("related = []", "related = [3, 8]")
    )
    runner = CliRunner()
    assert runner.invoke(cli.app, ["fetch", str(spec)], catch_exceptions=False).exit_code == 0
    out = tmp_path / "staging"
    run = runner.invoke(cli.app, ["build", str(spec), "-o", str(out)])
    assert run.exit_code == 0, run.output
    task = out / "product-decision.collective"
    assert list(out.glob("*/task.toml")) == [task / "task.toml"]
    meta = tomllib.loads((task / "task.toml").read_text())["metadata"]
    assert (meta["context_stage"], meta["cutoff"]) == ("proposal_opening", "2024-01-01T00:00:00Z")
    assert runner.invoke(cli.app, ["leakcheck", str(task)]).exit_code == 0
    instruction = (task / "instruction.md").read_text()
    assert "We should add widgets" in instruction and all(label in instruction for label in LABELS)
    seed = task / "environment/forge/seed/dump/org/proj"
    proposal, earlier = yaml.safe_load((seed / "issue.yml").read_text())
    assert proposal["number"] == 7 and earlier["number"] == 3
    assert proposal["state"] == "open" and not proposal["labels"] and not proposal["reactions"]
    assert not (seed / "comments/7.yml").exists()
    # Even a reply with the opening timestamp invalidates the opening condition.
    replies = seed / "comments/7.yml"
    replies.parent.mkdir(exist_ok=True)
    replies.write_text(yaml.safe_dump([{"poster_name": "bob", "created": meta["cutoff"]}]))
    audited = runner.invoke(cli.app, ["leakcheck", str(task)])
    assert audited.exit_code == 1 and "opening_comment" in audited.output
    replies.unlink()
    visible = "\n".join(p.read_text() for p in leakcheck.visible_files(task))
    for secret in (
        "Outcome in edited",
        thread.comments[4].body,
        "Reserved for curator",
        "Modern repository description",
    ):
        assert secret not in visible

    # Run the generated scripts against the same files with container paths relocated.
    def execute(script):
        source = script.read_text().replace("/app/answer.json", "answer.json")
        source = source.replace("mkdir -p /app", "true").replace(
            "/tests/ground_truth.json", str(task / "tests/ground_truth.json")
        )
        source = source.replace("/logs/verifier", ".")
        subprocess.run(["bash"], input=source, text=True, check=True, cwd=tmp_path)

    def reward():
        execute(task / "tests/test.sh")
        return (tmp_path / "reward.txt").read_text().strip()

    assert reward() == "0"
    execute(task / "solution/solve.sh")
    answer = tmp_path / "answer.json"
    assert json.loads(answer.read_text())["decision"] == outcome
    assert reward() == "1"
    for invalid in (
        "{}",
        "null",
        "{",
        '{"vote":"yes"}',
        '{"decision":"yes"}',
        json.dumps({"decision": next(label for label in LABELS if label != outcome)}),
    ):
        answer.write_text(invalid)
        assert reward() == "0"
