"""Seeded random votes: a stand-in for a model in pipeline checks. NOT a model.

A vote is a pure function of (seed, task name, options); no instruction, thread
or label is read. `draws` repeats it over many seeds and compares the
aggregate with the real votes, as a chance baseline.
"""

from __future__ import annotations

import hashlib
import random
from collections import Counter

MOCK_NAME = "simuser-mock-random"
VOTES = ("yes", "no", "abstain")
BINARY = ("yes", "no")


def mock_vote(seed: int, task_name: str, options: tuple[str, ...] = VOTES, draw: int = 0) -> str:
    """The vote for `task_name` under `seed` and `draw`: uniform over `options`, deterministic.

    Draw 0 is the base draw; each other draw id gives an independent vote.
    """
    key = f"{MOCK_NAME}|{seed}|{task_name}"
    if draw:
        key += f"|draw{draw}"
    if options != VOTES:
        key += "|" + ",".join(options)
    return random.Random(hashlib.sha256(key.encode()).digest()).choice(options)


def mock_answer(seed: int, task_name: str, options: tuple[str, ...] = VOTES, draw: int = 0) -> dict:
    return {
        "vote": mock_vote(seed, task_name, options, draw),
        "reasoning": f"MOCK: randomized vote (seed {seed}, draw {draw}), not a model. The instruction was not read.",
    }


def outcome(votes: list[str]) -> str:
    y, n = votes.count("yes"), votes.count("no")
    return "yes" if y > n else "no" if n > y else "tie"


def draws(real: dict[str, str], seeds: range, options: tuple[str, ...] = BINARY) -> dict:
    """Mock votes for every task in `real` under every seed, compared with `real`.

    `real` maps task name to the real vote. Each seed is one simulated
    electorate. The report gives the per-draw yes counts, their distribution,
    the mean yes share, how often the majority matched the real one, and each
    task's agreement rate.
    """
    tasks = sorted(real)
    rows = []
    for s in seeds:
        votes = {t: mock_vote(s, t, options) for t in tasks}
        rows.append({"seed": s, "votes": votes, "yes": sum(v == "yes" for v in votes.values())})
    n = len(rows)
    real_votes = [real[t] for t in tasks]
    real_outcome = outcome(real_votes)
    hist = Counter(r["yes"] for r in rows)
    return {
        "mock": True,
        "note": "Seeded random draws; not a model prediction.",
        "options": list(options),
        "n_draws": n,
        "n_tasks": len(tasks),
        "real": {"votes": real, "yes": real_votes.count("yes"), "outcome": real_outcome},
        "yes_count_histogram": {str(k): hist.get(k, 0) for k in range(len(tasks) + 1)},
        "mean_yes_share": sum(r["yes"] for r in rows) / (n * len(tasks)) if n and tasks else 0.0,
        "real_yes_share": real_votes.count("yes") / len(tasks) if tasks else 0.0,
        "outcome_match_rate": sum(outcome(list(r["votes"].values())) == real_outcome for r in rows) / n if n else 0.0,
        "exact_yes_count_rate": hist.get(real_votes.count("yes"), 0) / n if n else 0.0,
        "per_task_agreement": {t: sum(r["votes"][t] == real[t] for r in rows) / n for t in tasks} if n else {},
        "draws": rows,
    }
