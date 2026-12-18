"""Gold and silver labels on specs (docs/design/0007-gold-and-silver-labels.md)."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from simuser_prbench.cli import app
from simuser_prbench.spec import MIN_TRIALS_PER_TASK, Spec

HEAD = 'url = "https://github.com/org/proj/issues/1"\nproposition = "p"\n'
TASK = '\n[[tasks]]\nparticipant = "alice"\nevidence = "comment:5"\nvote = "yes"\n'
REVIEW = '\n[review]\nby = "a-reviewer"\ndate = 2026-12-18\nbasis = "{basis}"\n'
TRIALS = (
    '\n[review.trials]\nagents = ["codex/openrouter/openai/gpt-6.2-sol"]\n'
    "min_runs_per_task = {runs}\nexceptions = {exc}\noracle = {oracle}\n"
)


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
    spec = _load(tmp_path, 'quality = "gold"\n' + REVIEW.format(basis="human"))
    assert spec.review.by == "a-reviewer" and str(spec.review.date) == "2026-12-18"


def test_a_review_on_a_silver_spec_is_refused(tmp_path):
    with pytest.raises(ValueError, match="promotes the spec"):
        _load(tmp_path, REVIEW.format(basis="human"))


def test_trial_promotion_needs_enough_clean_runs(tmp_path):
    gold = 'quality = "gold"\n' + REVIEW.format(basis="trials")
    with pytest.raises(ValueError, match="needs a \\[review.trials\\]"):
        _load(tmp_path, gold)
    with pytest.raises(ValueError, match="min_runs_per_task 2 < 5; exceptions 1 != 0; oracle 0.5 != 1.0"):
        _load(tmp_path, gold + TRIALS.format(runs=2, exc=1, oracle=0.5))
    spec = _load(tmp_path, gold + TRIALS.format(runs=MIN_TRIALS_PER_TASK, exc=0, oracle=1.0))
    assert spec.review.trials.min_runs_per_task == MIN_TRIALS_PER_TASK


def test_human_promotion_carries_no_trials_record(tmp_path):
    with pytest.raises(ValueError, match="belongs to basis"):
        _load(tmp_path, 'quality = "gold"\n' + REVIEW.format(basis="human") + TRIALS.format(runs=5, exc=0, oracle=1.0))


def _trial(job: Path, task: str, agent: str, model: str | None, reward: float, exc: str | None = None) -> None:
    d = job / f"{task}__{len(list(job.glob(task + '__*')))}"
    d.mkdir(parents=True)
    d.joinpath("result.json").write_text(
        json.dumps(
            {
                "trial_name": d.name,
                "task_name": f"simuser-prbench/{task}",
                "config": {"agent": {"name": agent, "model_name": model}},
                "exception_info": {"exception_type": exc} if exc else None,
                "verifier_result": {"rewards": {"reward": reward}},
            }
        )
    )


def test_trials_summarises_runs_into_a_review_record(tmp_path):
    spec = tmp_path / "x-1.toml"
    spec.write_text(HEAD + TASK)
    tasks = ["x-1__alice", "x-1.topdown", "x-1.bottomup"]
    job = tmp_path / "jobs" / "2026-12-18__00-00-00"
    for t in tasks:
        _trial(job, t, "oracle", None, 1.0)
        for _ in range(MIN_TRIALS_PER_TASK):
            _trial(job, t, "codex", "openrouter/openai/gpt-6.2-sol", 0.0)
    _trial(job, "other-9__bob", "codex", "m", 1.0, exc="ApiUsageLimitError")  # another spec's task: ignored
    job.joinpath("result.json").write_text("{}")  # the job's own summary

    res = CliRunner().invoke(app, ["trials", str(spec), str(tmp_path / "jobs")])
    assert res.exit_code == 0, res.output
    assert 'agents = ["codex/openrouter/openai/gpt-6.2-sol"]' in res.output
    assert f"min_runs_per_task = {MIN_TRIALS_PER_TASK}" in res.output
    assert "exceptions = 0" in res.output and "oracle = 1.0" in res.output
    assert "not enough for gold" not in res.output

    _trial(job, "x-1__alice", "codex", "openrouter/openai/gpt-6.2-sol", 0.0, exc="AgentTimeoutError")
    res = CliRunner().invoke(app, ["trials", str(spec), str(job)])
    assert "AgentTimeoutError x1" in res.output and "not enough for gold" in res.output
