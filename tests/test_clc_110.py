"""Integration test: rebuild the clc-110 benchmark spec offline from data/raw.

Skipped when its raw cache is absent (run `simuser-prbench fetch specs/clc-110.toml`).
"""

import json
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
        "emilypi": "yes",
    }
    for p, r in tasks.items():
        assert r.ok, r.findings
        assert r.tier.tier == ("heavy" if p == "emilypi" else "light")
        assert r.ground_truth.signal == "comment"


def test_distribution_tasks_build_clean(built):
    _, _, _, dists = built
    for res in dists.values():
        assert res.ok, res.findings
        assert res.real == {"yes": 4, "no": 1, "abstain": 0}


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
    # The RFC is open; the thread it links to (closed before the cutoff) is mirrored beside it
    # (docs/design/0013-checkouts-and-linked-threads.md).
    assert {i["number"]: i["state"] for i in issues} == {110: "open", 22: "closed"}
    comments = yaml.safe_load((dump / "comments" / "110.yml").read_text())
    assert [c["poster_name"] for c in comments[-3:]] == ["Bodigrim", "chessai", "emilypi"]  # vote call, +1, +1
    assert all(c["poster_name"] != "tomjaguarpaw" for c in comments)


def test_emilypi_recut_is_rejected_by_the_verbatim_check(built, tmp_path, monkeypatch):
    """Her first comment opens with a quote of phadej, whose comment is visible (docs/design/0004-seed-spec-clc-110.md).

    The spec uses the formal vote instead, so `fetch` caches no commits at this
    cutoff; the checkouts at Bodigrim's cutoff, two hours earlier, stand in.
    """
    _, b, _, _ = built
    bodigrim = b.checkouts(b.thread().comment(1356819090).created_at)
    monkeypatch.setattr(b, "checkouts", lambda cutoff: bodigrim)
    res = b.build_task(
        TaskSpec(participant="emilypi", evidence="comment:1356838213", vote="yes"), Arms(), tmp_path, allow_errors=True
    )
    assert [f.check for f in res.findings if f.level == "error"] == ["verbatim"]


# ---------------------------------------------------------------- code repositories


def test_every_repository_is_checked_out_at_its_own_cutoff(built):
    out, b, _, _ = built
    task = out / "clc-110__tomjaguarpaw"
    dockerfile = (task / "environment" / "Dockerfile").read_text()
    instruction = (task / "instruction.md").read_text()
    cutoff = b.thread().comment(1374438159).created_at
    for c in b.checkouts(cutoff):
        assert c.date < cutoff.isoformat().replace("+00:00", "Z")
        assert f"git init -q -b {c.branch} /workspace/{c.repo}" in dockerfile
        assert f"git fetch -q --depth=200 https://github.com/{c.repo}.git {c.sha}" in dockerfile
        assert f"`/workspace/{c.repo}`, at commit `{c.sha[:12]}`" in instruction
    assert "libraries/base" in instruction  # the spec's note on ghc/ghc


def test_forge_restores_ghc_code_only(built):
    out, _, _, _ = built
    forge = out / "clc-110__tomjaguarpaw" / "environment" / "forge"
    manifest = json.loads((forge / "seed" / "fixups.json").read_text())
    assert manifest["orgs"] == ["ghc", "haskell"]
    assert manifest["code_repos"] == ["ghc/ghc"]
    ghc = forge / "seed" / "dump" / "ghc" / "ghc"
    assert sorted(p.name for p in ghc.iterdir()) == ["label.yml", "repo.yml"]
    assert yaml.safe_load((ghc / "repo.yml").read_text())["issues"] is False
    assert "D=/seed/dump/ghc/ghc/git" in (forge / "Dockerfile").read_text()


def test_bottomup_steps_reset_both_checkouts(built):
    out, _, _, _ = built
    task = out / "clc-110.bottomup"
    heads = (task / "environment" / "Dockerfile").read_text()
    for key in ("haskell__core-libraries-committee", "ghc__ghc"):
        assert f"/etc/simuser/checkout-heads/{key}" in heads
    setup = (task / "steps" / "chessai" / "workdir" / "setup.sh").read_text()
    assert "reset_checkout /workspace/ghc/ghc master http://localhost:3000/ghc/ghc.git" in setup
    assert "! -path /workspace/ghc/ghc " in setup
