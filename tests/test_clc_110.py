"""Integration test: rebuild the clc-110 benchmark spec offline from data/raw.

Skipped when its raw cache is absent (run `simuser-prbench fetch specs/clc-110.toml`).
"""

from pathlib import Path

import pytest
import yaml

from simuser_prbench.github import GitHub
from simuser_prbench.spec import Spec, TaskSpec
from simuser_prbench.taskgen import Arms, Builder

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "raw" / "github"
SPEC = ROOT / "specs" / "clc-110.toml"
pytestmark = pytest.mark.skipif(
    not (CACHE / "repos_haskell_core-libraries-committee_issues_110_comments.json").exists(),
    reason="clc-110 raw cache not present",
)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("tasks")
    spec = Spec.load(SPEC)
    b = Builder(spec, GitHub(CACHE, offline=True))
    tasks = {t.participant: b.build_task(t, Arms(), out) for t in spec.tasks}
    dists = {arm: b.build_distribution(arm, Arms(), out) for arm in ("topdown", "bottomup")}
    return out, b, tasks, dists


def test_individual_tasks_build_clean(built):
    _, _, tasks, _ = built
    assert {p: r.ground_truth.vote for p, r in tasks.items()} == {
        "tomjaguarpaw": "no",
        "chessai": "yes",
        "mixphix": "yes",
        "Bodigrim": "yes",
    }
    for r in tasks.values():
        assert r.ok, r.findings
        assert r.tier.tier == "light"
        assert r.ground_truth.signal == "comment"


def test_distribution_tasks_build_clean(built):
    _, _, _, dists = built
    for res in dists.values():
        assert res.ok, res.findings
        assert res.real == {"yes": 3, "no": 1, "abstain": 0}


def test_lone_no_sees_the_vote_so_far_but_not_his_own(built):
    out, _, _, _ = built
    dump = (
        out
        / "clc-110__tomjaguarpaw"
        / "environment"
        / "forge"
        / "seed"
        / "dump"
        / "haskell"
        / "core-libraries-committee"
    )
    issues = yaml.safe_load((dump / "issue.yml").read_text())
    assert [i["state"] for i in issues] == ["open"]
    comments = yaml.safe_load((dump / "comments" / "110.yml").read_text())
    assert [c["poster_name"] for c in comments[-3:]] == ["Bodigrim", "chessai", "emilypi"]  # vote call, +1, +1
    assert all(c["poster_name"] != "tomjaguarpaw" for c in comments)


def test_emilypi_recut_is_rejected_by_the_verbatim_check(built, tmp_path):
    """Her first comment opens with a quote of phadej, whose comment is visible (docs/design/0004-seed-spec-clc-110.md)."""
    _, b, _, _ = built
    res = b.build_task(
        TaskSpec(participant="emilypi", evidence="comment:1356838213", vote="yes"), Arms(), tmp_path, allow_errors=True
    )
    assert [f.check for f in res.findings if f.level == "error"] == ["verbatim"]
