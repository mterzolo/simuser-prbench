"""Aggregation over synthetic Harbor job directories (no model runs)."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from simuser_prbench import aggregate as agg
from simuser_prbench.cli import app

REAL = {"a": "yes", "b": "no", "c": "no"}


def make_task(root: Path, dataset: str, slug: str, real: str, extra_meta: str = "") -> str:
    d = root / dataset / f"rfc-1__{slug}"
    (d / "tests").mkdir(parents=True)
    (d / "task.toml").write_text(
        f'[metadata]\nrfc_id = "rfc-1"\nparticipant_id = "{slug.upper()}"\ncutoff = "2020-01-01T00:00:00Z"\n'
        f'scrub_arm = "off"\n{extra_meta}'
    )
    (d / "tests" / "ground_truth.json").write_text(json.dumps({"vote": real}))
    return f"{dataset}/rfc-1__{slug}"


def make_trial(job: Path, name: str, task_path: str, vote, reward: float, model="m1", exc=None, tokens=None):
    d = job / name
    (d / "artifacts" / "app").mkdir(parents=True)
    if vote is not None:
        (d / "artifacts" / "app" / "answer.json").write_text(json.dumps({"vote": vote, "reasoning": "r"}))
    (d / "result.json").write_text(
        json.dumps(
            {
                "trial_name": name,
                "task_id": {"path": task_path},
                "config": {"agent": {"name": "claude-code", "model_name": model}},
                "agent_result": {
                    "n_input_tokens": tokens,
                    "n_output_tokens": tokens,
                    "cost_usd": 0.5 if tokens else None,
                },
                "verifier_result": {"rewards": {"reward": reward}},
                "exception_info": exc,
            }
        )
    )


@pytest.fixture
def jobs(tmp_path):
    """Default arm: a votes yes x3; b no, no, yes; c abstain, missing, no.

    opened arm: every participant votes yes x2.
    """
    tasks = {s: make_task(tmp_path, "tasks", s, v) for s, v in REAL.items()}
    opened = {
        s: make_task(tmp_path, "datasets/cutoff-opened", s, v, 'cutoff_mode = "opened"\n') for s, v in REAL.items()
    }
    job = tmp_path / "jobs" / "default"
    job.mkdir(parents=True)
    (job / "result.json").write_text(json.dumps({"id": "job-level", "stats": {}}))  # not a trial
    samples = {"a": ["yes", "yes", "yes"], "b": ["no", "no", "yes"], "c": ["abstain", None, "no"]}
    for slug, votes in samples.items():
        for i, v in enumerate(votes):
            exc = {"exception_type": "AgentTimeoutError"} if v is None else None
            make_trial(job, f"{slug}-{i}", tasks[slug], v, float(v == REAL[slug]), exc=exc, tokens=100)
    job2 = tmp_path / "jobs" / "opened"
    for slug, real in REAL.items():
        for i in range(2):
            make_trial(job2, f"{slug}-{i}", opened[slug], "yes", float(real == "yes"))
    return tmp_path


def load(root: Path):
    trials = [agg.load_trial(d, [root]) for d in agg.find_trial_dirs([root / "jobs"])]
    return [t for t in trials if isinstance(t, agg.Trial)], [t for t in trials if isinstance(t, agg.Skipped)]


def test_groups_by_variant_and_scores(jobs):
    trials, skipped = load(jobs)
    assert len(trials) == 15 and not skipped
    reports = {r.variant: r for r in agg.aggregate(trials)}
    default = reports["cutoff=evidence persona=handle scrub=off"]
    assert default.n_trials == 9 and default.n_exceptions == 1
    assert default.accuracy == pytest.approx(6 / 9)
    assert default.input_tokens == 900 and default.cost_usd == pytest.approx(4.5)
    rfc = default.rfcs[0]
    tasks = {t.task_slug: t for t in rfc.tasks}
    assert tasks["b"].votes == ["no", "no", "yes"] and tasks["b"].majority == "no"
    assert tasks["c"].votes == ["abstain", "invalid", "no"] and tasks["c"].majority == "split"
    # Each participant weighted equally: a=1 yes; b=2/3 no, 1/3 yes; c=1/3 each of abstain, invalid, no.
    assert rfc.sim_shares["yes"] == pytest.approx((1 + 1 / 3) / 3)
    assert rfc.sim_shares["invalid"] == pytest.approx(1 / 9)
    assert rfc.real_shares == pytest.approx({"yes": 1 / 3, "no": 2 / 3, "abstain": 0, "invalid": 0})
    expected = 0.5 * sum(abs(rfc.real_shares[b] - rfc.sim_shares[b]) for b in agg.BUCKETS)
    assert rfc.distribution_error == pytest.approx(expected)
    # Majorities: a yes, b no, c split -> tie; real: 1 yes, 2 no -> no.
    assert (rfc.sim_outcome, rfc.real_outcome, rfc.outcome_match) == ("tie", "no", False)

    # Real votes yes, no, no: 2 of 3 pairs differ.
    assert rfc.real_disagreement == pytest.approx(2 / 3)
    # Per-task shares: a=yes 1; b=no 2/3, yes 1/3; c=abstain, invalid, no 1/3 each.
    p_same_ab = 1 / 3
    p_same_ac = 0.0
    p_same_bc = (2 / 3) * (1 / 3)
    assert rfc.sim_disagreement == pytest.approx(1 - (p_same_ab + p_same_ac + p_same_bc) / 3)

    opened = reports["cutoff=opened persona=handle scrub=off"].rfcs[0]
    assert opened.sim_shares["yes"] == 1.0 and opened.sim_outcome == "yes"
    assert opened.distribution_error == pytest.approx(2 / 3)
    assert opened.accuracy == pytest.approx(1 / 3)
    assert opened.sim_disagreement == 0.0  # everyone always votes yes


def test_missing_task_dir_is_reported(jobs, tmp_path):
    trials = [agg.load_trial(d, [tmp_path / "nowhere"]) for d in agg.find_trial_dirs([jobs / "jobs"])]
    assert all(isinstance(t, agg.Skipped) for t in trials)


def test_invalid_answers(tmp_path):
    for body, expected in [('{"vote": " YES "}', "yes"), ('{"vote": "maybe"}', "invalid"), ("nope", "invalid")]:
        d = tmp_path / expected / body.replace('"', "").replace(" ", "")
        (d / "artifacts" / "app").mkdir(parents=True)
        (d / "artifacts" / "app" / "answer.json").write_text(body)
        assert agg._answer_vote(d) == expected


def test_cli_markdown_and_json(jobs, tmp_path):
    out = tmp_path / "report.json"
    r = CliRunner().invoke(
        app, ["aggregate", str(jobs / "jobs"), "--tasks-root", str(jobs), "--json", str(out)], catch_exceptions=False
    )
    assert r.exit_code == 0
    assert "| cutoff=opened persona=handle scrub=off | claude-code | m1 | 6 | 0 | 33% |" in r.output
    assert "| b | 2020-01-01T00:00:00Z | no | no, no, yes | no | 67% |" in r.output
    data = json.loads(out.read_text())
    assert len(data["groups"]) == 2 and data["skipped"] == []


@pytest.mark.parametrize("arm", ["topdown", "bottomup"])
def test_distribution_trials_are_reported_separately(tmp_path, arm):
    task = tmp_path / f"toy.{arm}"
    task.mkdir()
    (task / "task.toml").write_text(f'[metadata]\narm = "{arm}"\nparticipants = ["a", "b"]\n')
    make_trial(tmp_path, "trial", task.name, None, 1)
    result = agg.load_trial(tmp_path / "trial", [tmp_path])
    assert isinstance(result, agg.Skipped)
    assert "distribution" in result.reason


def test_missing_ground_truth_is_not_counted(tmp_path):
    task = make_task(tmp_path, "tasks", "a", "yes")
    (tmp_path / task / "tests" / "ground_truth.json").unlink()
    make_trial(tmp_path, "trial", task, "yes", 1)
    assert isinstance(agg.load_trial(tmp_path / "trial", [tmp_path]), agg.Skipped)
