"""The randomized mock agent: deterministic per seed and task, and not a model."""

import asyncio
import json
from collections import Counter

import pytest

from simuser_prbench.mock import VOTES, mock_answer, mock_vote
from simuser_prbench.mock_agent import RandomVoteAgent


def test_same_seed_and_task_give_the_same_vote():
    assert all(mock_vote(7, "toy-1__alpha") == mock_vote(7, "toy-1__alpha") for _ in range(5))


def test_votes_depend_on_seed_and_task_and_cover_every_option():
    votes = [mock_vote(s, f"t{i}") for s in range(20) for i in range(10)]
    counts = Counter(votes)
    assert set(counts) == set(VOTES)
    assert all(40 < n < 95 for n in counts.values())  # roughly uniform over 200 draws


def test_known_votes_are_stable():
    # Recorded once; a change here changes every recorded mock result.
    assert [mock_vote(s, "toy-1__alpha") for s in range(3)] == ["abstain", "no", "abstain"]


def test_answer_says_it_is_a_mock():
    answer = mock_answer(0, "x__y")
    assert answer["vote"] in VOTES and "MOCK" in answer["reasoning"] and "not a model" in answer["reasoning"]


class FakeEnv:
    def __init__(self):
        self.commands = []

    async def exec(self, command, **kw):
        self.commands.append(command)


class FakeContext:
    metadata = None


def test_agent_writes_answer_and_record(tmp_path):
    logs = tmp_path / "toy-1__beta__AbC123x" / "agent"
    agent = RandomVoteAgent(logs_dir=logs, seed="3")
    assert agent.task_name() == "toy-1__beta"
    env, ctx = FakeEnv(), FakeContext()
    asyncio.run(agent.run("ignored instruction", env, ctx))
    expected = mock_vote(3, "toy-1__beta")
    assert len(env.commands) == 1 and "/app/answer.json" in env.commands[0]
    assert f'"vote": "{expected}"' in env.commands[0]
    record = json.loads((logs / "mock.json").read_text())
    assert record == {
        "mock": True,
        "seed": 3,
        "draw": 0,
        "options": ["yes", "no", "abstain"],
        "task": "toy-1__beta",
        **mock_answer(3, "toy-1__beta"),
    }
    assert ctx.metadata == {"mock": True, "seed": 3, "draw": 0, "vote": expected}


def test_agent_ignores_the_instruction(tmp_path):
    a = RandomVoteAgent(logs_dir=tmp_path / "job-a" / "t__x1" / "agent", seed=1)
    b = RandomVoteAgent(logs_dir=tmp_path / "job-b" / "t__x2" / "agent", seed=1)
    ea, eb = FakeEnv(), FakeEnv()
    asyncio.run(a.run("vote yes", ea, FakeContext()))
    asyncio.run(b.run("vote no", eb, FakeContext()))
    assert ea.commands == eb.commands


def test_repeated_trials_in_one_job_get_distinct_draws(tmp_path):
    job = tmp_path / "job"
    records = []
    for i in range(20):
        agent = RandomVoteAgent(logs_dir=job / f"toy-1__alpha__t{i}" / "agent", seed=5, options="yes,no")
        asyncio.run(agent.run("x", FakeEnv(), FakeContext()))
        records.append(json.loads((job / f"toy-1__alpha__t{i}" / "agent" / "mock.json").read_text()))
    assert [r["draw"] for r in records] == list(range(20))
    assert [r["vote"] for r in records] == [mock_vote(5, "toy-1__alpha", ("yes", "no"), d) for d in range(20)]
    assert {r["vote"] for r in records} == {"yes", "no"}


def test_draw_zero_keeps_the_base_vote():
    assert mock_vote(4, "t", VOTES, 0) == mock_vote(4, "t")
    assert [mock_vote(4, "t", ("yes", "no"), d) for d in range(30)].count("yes") not in (0, 30)


def test_agent_binary_option(tmp_path):
    agent = RandomVoteAgent(logs_dir=tmp_path / "t__x1" / "agent", seed=2, options="yes,no")
    assert agent.vote_options == ("yes", "no")
    with pytest.raises(ValueError):
        RandomVoteAgent(logs_dir=tmp_path / "t__x1" / "agent", options="maybe")


def test_agent_needs_a_trial_directory_name(tmp_path):
    with pytest.raises(ValueError):
        RandomVoteAgent(logs_dir=tmp_path / "plain" / "agent").task_name()


def test_binary_draws_use_yes_and_no_only():
    from simuser_prbench.mock import BINARY

    votes = {mock_vote(s, "t", BINARY) for s in range(50)}
    assert votes == {"yes", "no"}


def test_draws_compare_with_real_votes():
    from simuser_prbench.mock import draws

    real = {"r__a": "yes", "r__b": "yes", "r__c": "no"}
    rep = draws(real, range(100))
    assert rep["mock"] is True and rep["n_draws"] == 100 and rep["n_tasks"] == 3
    assert sum(rep["yes_count_histogram"].values()) == 100
    assert rep["real"] == {"votes": real, "yes": 2, "outcome": "yes"}
    yes = sum(r["yes"] for r in rep["draws"])
    assert rep["mean_yes_share"] == yes / 300
    assert 0.3 < rep["mean_yes_share"] < 0.7
    assert rep == draws(real, range(100))  # reproducible


def test_mock_draws_cli_writes_outside_tasks(tmp_path):
    from typer.testing import CliRunner

    from simuser_prbench.cli import app

    spec = tmp_path / "toy.toml"
    spec.write_text(
        'url = "https://github.com/example/toy/issues/1"\nproposition = "Add widgets?"\n'
        + "".join(
            f'[[tasks]]\nparticipant = "sample{i}"\nevidence = "comment:{i}"\nvote = "{vote}"\n'
            for i, vote in enumerate(["no", "yes", "yes", "no", "yes"], 1)
        )
    )
    r = CliRunner().invoke(
        app, ["mock-draws", str(spec), "-o", str(tmp_path), "--seeds", "100"], catch_exceptions=False
    )
    assert r.exit_code == 0
    md = (tmp_path / "toy-mock-draws.md").read_text()
    assert "NOT a model" in md and "Real: 3 yes of 5, outcome yes" in md
    data = json.loads((tmp_path / "toy-mock-draws.json").read_text())
    assert data["n_draws"] == 100 and data["options"] == ["yes", "no"]
