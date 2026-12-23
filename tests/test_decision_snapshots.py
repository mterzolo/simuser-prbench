"""Decision snapshots, and GitHub Discussions and Discourse as sources
(docs/design/0014-decision-snapshots-and-new-communities.md). No network."""

import json
import tomllib
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from conftest import at
from typer.testing import CliRunner

from simuser_prbench import cli, leakcheck
from simuser_prbench.discourse import Discourse, DiscourseCacheMiss, markdown
from simuser_prbench.forge import gitea_username
from simuser_prbench.github import GitHub
from simuser_prbench.models import Comment, Edit, TimelineEvent
from simuser_prbench.snapshot import collective_snapshot, text_at
from simuser_prbench.spec import Spec, acted_at
from simuser_prbench.timeutil import iso

SPECS = Path(__file__).parents[1] / "specs"
BASE, HEAD = "a" * 40, "b" * 40
REVISION = {
    "base_sha": BASE,
    "head_sha": HEAD,
    "maintainer": "carol",
    "evidence": "comment:5",
    "outcome": "decline",
    "notes": "Reserved for curator review.",
}


def write_pr(tmp_path, **fields):
    spec = tmp_path / "case.yaml"
    spec.write_text(yaml.safe_dump({"url": "https://github.com/org/proj/pull/7", "proposition": "Add it.", **fields}))
    return spec


def write_issue(tmp_path, url="https://github.com/org/proj/issues/7", top="", **decision):
    fields = {"type": "product_taste", "outcome": "decline", "evidence": "comment:5", **decision}
    body = "\n".join(f"{k} = {json.dumps(v)}" for k, v in fields.items())
    spec = tmp_path / "case.toml"
    spec.write_text(f'url = "{url}"\nproposition = "Add it."\n{top}\n[decision]\n{body}\n')
    return spec


class Source:
    """A GitHub client over one thread."""

    def __init__(self, thread):
        self.thread = thread

    def get(self, path):
        return {"color": "abcdef"}

    def fetch_thread(self, repo, number, with_reactions=True):
        return self.thread

    def with_review_edits(self, repo, number, thread):
        return thread

    def commit_before(self, repo, cutoff, branch):
        return {"branch": "main", "sha": "c" * 40, "date": "2023-12-31T00:00:00Z"}

    def revision_diff(self, repo, number, base, head, cutoff):
        self.diff_cutoff = cutoff
        return "+proposed change"


def build(monkeypatch, tmp_path, spec, source):
    monkeypatch.setattr(cli, "_gh", lambda *a, **kw: source)
    out = tmp_path / "built"
    result = CliRunner().invoke(cli.app, ["build", str(spec), "-o", str(out)], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    (task,) = [p for p in out.iterdir() if p.is_dir()]
    return task


# ---------------------------------------------------------------- spec


def test_a_pr_has_one_layout(tmp_path):
    spec = Spec.load(write_pr(tmp_path, decision_snapshot=REVISION))
    assert [k for k, _ in spec.versions.entries()] == ["decision_snapshot"]
    other = {**REVISION, "head_sha": "d" * 40, "evidence": "comment:6"}
    for bad in (
        {"decision_snapshot": REVISION, "opening_snapshot": other},
        {"decision_snapshot": REVISION, "edited_versions": [other]},
        {"opening_snapshot": {**REVISION, "context": "decision_snapshot"}},
    ):
        with pytest.raises(ValueError, match="snapshot"):
            Spec.load(write_pr(tmp_path, **bad))


def test_cut_before_needs_a_decision_snapshot(tmp_path):
    with pytest.raises(ValueError, match="cut_before"):
        Spec.load(write_issue(tmp_path, cut_before="comment:4"))
    Spec.load(write_issue(tmp_path, cut_before="comment:4", context="decision_snapshot"))


def test_new_source_urls(tmp_path):
    forum = Spec.load(write_issue(tmp_path, url="https://forums.swift.org/t/se-1-x/99", evidence="topic:120")).rfc
    assert (forum.source, forum.repo, forum.number) == ("discourse", "swiftlang/swift-evolution", 99)
    talk = "https://github.com/vuejs/rfcs/discussions/369"
    rfc = Spec.load(write_issue(tmp_path, url=talk, top='title = "T"')).rfc
    assert (rfc.source, rfc.repo, rfc.number) == ("github_discussion", "vuejs/rfcs", 369)
    with pytest.raises(ValueError, match="title"):
        Spec.load(write_issue(tmp_path, url=talk))
    with pytest.raises(ValueError, match="no proposal repository"):
        Spec.load(write_issue(tmp_path, url="https://forum.example.org/t/x/9"))
    with pytest.raises(ValueError, match="topic evidence"):
        Spec.load(write_issue(tmp_path, evidence="topic:120"))


@pytest.mark.parametrize("path", sorted(SPECS.glob("*.yaml")), ids=lambda p: p.stem)
def test_committed_pr_specs_load(path):
    assert Spec.load(path).versions


# ---------------------------------------------------------------- cutoff and visibility


def test_decision_snapshot_shows_the_discussion_but_not_the_decision(tmp_path, monkeypatch, thread):
    thread.kind = "pull"
    # The close lands a minute before the closing comment: the snapshot ends at the close.
    close = at(5) - timedelta(minutes=1)
    thread.timeline = [TimelineEvent(event="closed", actor="carol", created_at=close)]
    source = Source(thread)
    task = build(monkeypatch, tmp_path, write_pr(tmp_path, decision_snapshot=REVISION), source)
    assert task.name == "case.decision_snapshot.collective"
    meta = tomllib.loads((task / "task.toml").read_text())
    assert meta["metadata"]["context_stage"] == "decision_snapshot"
    assert meta["metadata"]["cutoff"] == iso(close) and source.diff_cutoff == close
    seed = task / "environment/forge/seed/dump/org/proj"
    assert yaml.safe_load((seed / "issue.yml").read_text())[0]["state"] == "open"
    shown = (seed / "comments/7.yml").read_text()
    assert "maintenance burden" in shown and "Closing: we will not" not in shown and "Sad to see" not in shown
    visible = "\n".join(p.read_text() for p in leakcheck.visible_files(task))
    assert "Reserved for curator" not in visible
    assert CliRunner().invoke(cli.app, ["leakcheck", str(task)]).exit_code == 0


def test_cut_before_ends_the_snapshot_earlier(tmp_path, monkeypatch, thread):
    spec = write_issue(tmp_path, context="decision_snapshot", cut_before="comment:3")
    task = build(monkeypatch, tmp_path, spec, Source(thread))
    seed = task / "environment/forge/seed/dump/org/proj"
    assert [c["poster_name"] for c in yaml.safe_load((seed / "comments/7.yml").read_text())] == ["bob", "carol"]
    late = write_issue(tmp_path, context="decision_snapshot", cut_before="comment:6")
    with pytest.raises(ValueError, match="not before the decision"):
        build(monkeypatch, tmp_path, late, Source(thread))


def test_acted_at_ignores_other_people(thread):
    thread.timeline = [TimelineEvent(event="closed", actor="bob", created_at=at(5) - timedelta(minutes=1))]
    assert acted_at(thread, "carol", at(5)) == (at(5), None)


def test_prior_text_warns_and_later_records_block(tmp_path, monkeypatch, thread):
    thread.comment(4).body = "Agreed. " + thread.comment(5).body + " That is what I expect to read by 2025-06-01."
    thread.comment(5).body = "Closing: we will not add widgets. That is what I expect to read."
    task = build(monkeypatch, tmp_path, write_issue(tmp_path, context="decision_snapshot"), Source(thread))
    args = {"cutoff": at(5), "participant": [], "ground_truth_text": thread.comment(5).body, "rfc_issue_number": 7}
    findings = leakcheck.check_task(task, **args, decision_snapshot=True)
    assert {f.check for f in findings} == {"verbatim", "future_date"}
    assert {f.level for f in findings} == {"warning"}
    assert "error" in {f.level for f in leakcheck.check_task(task, **args)}
    comments = task / "environment/forge/seed/dump/org/proj/comments/7.yml"
    rows = yaml.safe_load(comments.read_text())
    rows[-1]["created"] = iso(at(5))
    comments.write_text(yaml.safe_dump(rows))
    late = leakcheck.check_task(task, **args, decision_snapshot=True)
    assert [f.check for f in late if f.level == "error"] == ["future_comment"]


def test_text_at_with_lost_revisions():
    lost = [Edit(edited_at=at(1), body=None)]
    assert text_at("live", lost, at(2)) == ("live", None)
    assert text_at("live", lost, at(1))[1] == "edit_history_starts_after_cutoff"


# ---------------------------------------------------------------- GitHub


def test_force_pushed_head_is_a_verifiable_revision(tmp_path, monkeypatch):
    gh = GitHub(tmp_path)
    monkeypatch.setattr(
        gh,
        "get",
        lambda path, paginate=False: (
            [{"event": "head_ref_force_pushed", "commit_id": HEAD, "created_at": iso(at(1))}]
            if path.endswith("timeline")
            else []
            if path.endswith("commits")
            else {"merge_base_commit": {"sha": BASE}}
        ),
    )
    cached = gh._cache_path(f"git-diff-v1/org/proj/{BASE}/{HEAD}")
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps("+diff"))
    assert gh.revision_diff("org/proj", 7, BASE, HEAD, at(2)) == "+diff"
    for cutoff in (at(0.5), at(1)):
        with pytest.raises(ValueError, match="not a verifiable"):
            gh.revision_diff("org/proj", 7, BASE, HEAD, cutoff)


def test_review_edits_are_rewound(tmp_path, monkeypatch, thread):
    thread.comments = [
        Comment(id=8, author="dave", created_at=at(1), updated_at=at(1), kind="review", body="[review: COMMENTED]\n\n+1 after all"),
        Comment(id=9, author="erin", created_at=at(1), updated_at=at(3), kind="review_comment", body="nit"),
    ]  # fmt: skip
    gh = GitHub(tmp_path)

    def graphql(query, **variables):
        if "id" in variables:
            edits = [{"editedAt": iso(at(1)), "diff": "Torn."}, {"editedAt": iso(at(4)), "diff": "+1 after all"}]
            return {"data": {"node": {"userContentEdits": {"nodes": edits}}}}
        review = {"id": "R", "databaseId": 8, "lastEditedAt": iso(at(4)), "comments": {"nodes": []}}
        reviews = {"nodes": [review], "pageInfo": {"hasNextPage": False, "endCursor": None}}
        return {"data": {"repository": {"pullRequest": {"reviews": reviews}}}}

    monkeypatch.setattr(gh, "graphql", graphql)
    shown = collective_snapshot(gh.with_review_edits("org/proj", 7, thread), at(2), opening=False).thread.comments
    # The inline comment's later `updated_at` is not an edit, so it stays.
    assert [c.body for c in shown] == ["[review: COMMENTED]\n\nTorn.", "nit"]


def test_discussion_replies_join_the_thread_in_time_order(tmp_path, monkeypatch):
    def node(i, day, **extra):
        author = {"login": f"user{i}", "databaseId": i}
        return {"databaseId": i, "url": f"u{i}", "createdAt": iso(at(day)), "lastEditedAt": None, "body": f"c{i}",
                "author": author, "userContentEdits": {"nodes": []}, **extra}  # fmt: skip

    none = {"totalCount": 0, "nodes": []}
    top = [node(1, 1, replies={"totalCount": 1, "nodes": [node(3, 3)]}), node(2, 2, replies=none)]
    react = {"nodes": [{"content": "THUMBS_UP", "createdAt": iso(at(1)), "user": {"login": "x", "databaseId": 4}}]}
    discussion = {
        **node(0, 0), "title": "Live title", "closedAt": None, "labels": {"nodes": [{"name": "RFC"}]}, "reactions": react,
        "comments": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": top},
    }  # fmt: skip
    gh = GitHub(tmp_path)
    monkeypatch.setattr(gh, "graphql", lambda q, **kw: {"data": {"repository": {"discussion": discussion}}})
    t = gh.fetch_discussion("vuejs/rfcs", 369)
    assert [c.id for c in t.comments] == [1, 2, 3] and t.body_reactions[0].content == "+1"
    # Its labels have no dates, so a snapshot shows none.
    assert collective_snapshot(t, at(2.5), opening=False).thread.final_labels == []


# ---------------------------------------------------------------- Discourse


def post(i, number, day, *, version=1, updated=None, kind=1, raw=None):
    return {"id": i, "post_number": number, "post_type": kind, "username": f"user{i}", "user_id": i, "version": version,
            "created_at": iso(at(day)), "updated_at": iso(at(updated or day)), "raw": raw or f"p{i}"}  # fmt: skip


@pytest.fixture
def forum(tmp_path):
    """Topic 9 (a review, its last post on a second page) and topic 12 (the announcement)."""
    d = tmp_path / "raw" / "discourse" / "forums.swift.org"
    d.mkdir(parents=True)
    review = {
        "title": "SE-1: X",
        "slug": "se-1-x",
        "post_stream": {"stream": [1, 2, 3, 4], "posts": [post(1, 1, 0), post(2, 2, 2), post(3, 3, 1, updated=9)]},
    }
    more = {"post_stream": {"posts": [post(4, 4, 3, kind=3)]}}
    decided = {
        "title": "[Rejected] SE-1: X",
        "slug": "r",
        "post_stream": {"stream": [5], "posts": [post(5, 1, 6, raw="The group rejects it.")]},
    }
    for name, data in {"topic_9": review, "topic_9_posts_1": more, "topic_12": decided}.items():
        (d / f"{name}.json").write_text(json.dumps(data))
    return tmp_path


def test_topic_as_thread(forum):
    client = Discourse(forum / "raw" / "discourse", offline=True)
    t = client.fetch_topic("forums.swift.org", 9)
    assert (t.ref, t.repo, t.author, t.body) == ("forums.swift.org#9", "swiftlang/swift-evolution", "user1", "p1")
    # In time order, without the notice, and an unrevised post is not "edited".
    assert [c.id for c in t.comments] == [3, 2] and not t.comments[0].edited_after_creation
    with pytest.raises(DiscourseCacheMiss):
        client.fetch_topic("forums.swift.org", 10)


def test_opening_post_edited_after_the_cutoff_is_refused(forum):
    t = Discourse(forum / "raw" / "discourse", offline=True).fetch_topic("forums.swift.org", 9)
    t.body_updated_at = at(4)
    assert collective_snapshot(t, at(5), opening=False)
    with pytest.raises(ValueError, match="no public edit history"):
        collective_snapshot(t, at(4), opening=False)
    with pytest.raises(ValueError, match="no public edit history"):
        collective_snapshot(t, t.created_at, opening=True)


def test_forum_decision_build(forum, tmp_path, monkeypatch, thread):
    url = "https://forums.swift.org/t/se-1-x/9"
    spec = write_issue(tmp_path, url=url, evidence="topic:12", context="decision_snapshot")
    monkeypatch.setattr(cli, "_forum", lambda *a, **kw: Discourse(forum / "raw" / "discourse", offline=True))
    task = build(monkeypatch, tmp_path, spec, Source(thread))
    meta = tomllib.loads((task / "task.toml").read_text())["metadata"]
    assert (meta["cutoff"], meta["rfc_ref"]) == (iso(at(6)), "forums.swift.org#9")
    assert json.loads((task / "tests/ground_truth.json").read_text())["reasoning"] == "The group rejects it."
    issue = task / "environment/forge/seed/dump/swiftlang/swift-evolution/issue.yml"
    assert yaml.safe_load(issue.read_text())[0]["number"] == 9
    assert "Rejected" not in "\n".join(p.read_text() for p in leakcheck.visible_files(task))


def test_quotes_become_markdown():
    raw = '[quote="ann, post:2, topic:9"]\n[quote="bob"]\nold\n[/quote]\nnew\n[/quote]\n\nMy reply.'
    text = markdown(raw)
    assert "[quote" not in text and "[/quote]" not in text
    assert text.startswith("> ") and "new" in text and text.endswith("My reply.")


def test_reserved_forge_names_are_renamed():
    assert gitea_username("ghost") == "ghost-user" and gitea_username("API") == "API-user"
    assert gitea_username("ghostwriter") == "ghostwriter"
