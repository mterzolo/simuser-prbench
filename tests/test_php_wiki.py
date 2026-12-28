"""The wiki.php.net source: parsing, rewinding and building
(docs/design/0010-php-rfcs-and-the-wiki-asset.md)."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from simuser_prbench import dokuwiki, leakcheck, phpwiki
from simuser_prbench.phpwiki import PhpWiki, WikiCacheMiss, footer, polls_in
from simuser_prbench.spec import Spec, TaskSpec, resolve_ground_truth
from simuser_prbench.tiers import wiki_tier


def _row_new(user: str, choice: int, at: str) -> str:
    cells = ['<td class="data_data">&nbsp;</td>', '<td class="data_data">&nbsp;</td>']
    cells[choice] = f'<td class="data_data"><img src="/lib/images/success.png" title="{at}"></td>'
    return (
        f'<tr class="data_row"><td class="data_caption"><a href="https://people.php.net/{user}">{user}</a></td>'
        + "".join(cells)
        + "</tr>"
    )


def _row_old(user: str, choice: int, at: str) -> str:
    cells = ['<td class="notokay">&nbsp;</td>', '<td class="notokay">&nbsp;</td>']
    cells[choice] = f'<td class="okay"><img src="/lib/images/success.png" title="{at}"></td>'
    return f'<tr><td class="rightalign">{user}&nbsp({user})</td>' + "".join(cells) + "</tr>"


def _page(body: str, votes: list[tuple[str, int, str]], modified: str, editor: str, old: bool = False) -> str:
    if old:
        rows = "".join(_row_old(*v) for v in votes)
        table = (
            '<table class="inline"><tr class="row0"><th class="centeralign" colspan="3">Add widgets?</th></tr>'
            '<tr class="row1"><th class="col0">Real name</th><td>Yes</td><td>No</td></tr>' + rows + "</table>"
        )
        foot = f'<div class="docInfo">Last modified: {modified} by {editor}</div>'
    else:
        rows = "".join(_row_new(*v) for v in votes)
        table = (
            '<table class="doodle__results"><thead><tr class="title_row"><th class="title_caption">Add widgets?</th></tr>'
            '<tr class="fields_row"><th class="fields_caption">Real name</th><th class="fields_data">Yes</th>'
            '<th class="fields_data">No</th></tr></thead><tbody>'
            + rows
            + '<tr class="title_row"><td class="title_caption">This poll has been closed.</td></tr></tbody></table>'
        )
        iso = modified.replace("/", "-").replace(" ", "T") + ":00+0000"
        foot = (
            f'<div class="docInfo">Last modified: <time datetime="{iso}">{modified}</time> by <bdi>{editor}</bdi></div>'
        )
    form = f'<form name="doodle__form" id="doodle__form__add_widgets">{table}</form>'
    return f'<html><div class="page group"><h1>PHP RFC: Widgets</h1>{body}{form}</div>{foot}</html>'


FINAL = [("alice", 0, "2024/03/01 10:00"), ("bob", 1, "2024/03/02 09:00"), ("carol", 0, "2024/03/03 12:00")]


@pytest.fixture
def wiki(tmp_path: Path) -> PhpWiki:
    d = tmp_path / "phpwiki" / "widgets"
    d.mkdir(parents=True)
    # Final page: carol voted yes on 03-03 after first voting no on 03-01 (seen in a capture).
    (d / "current.html").write_text(_page("<p>Status: Accepted</p>", FINAL, "2024/03/20 08:00", "alice"))
    captures = {
        # draft, old markup, no votes
        "20240210000000": _page("<p>Status: Draft. Vote ends 2024-03-15.</p>", [], "2024/02/09 10:00", "alice", True),
        # during voting: the voting revision, with alice's vote and carol's first vote
        "20240301120000": _page(
            "<p>Status: Voting. Vote ends 2024-03-15.</p>",
            [("alice", 0, "2024/03/01 10:00"), ("carol", 1, "2024/03/01 11:00")],
            "2024/02/28 18:00",
            "alice",
        ),
        "20240325000000": _page("<p>Status: Accepted</p>", FINAL, "2024/03/20 08:00", "alice"),
    }
    for ts, html in captures.items():
        (d / f"wb_{ts}.html").write_text(html)
    (d / "captures.json").write_text(json.dumps(sorted(captures)))
    return PhpWiki(tmp_path / "phpwiki", offline=True)


def at(s: str) -> datetime:
    return datetime.strptime(s, "%Y/%m/%d %H:%M").replace(tzinfo=UTC)


def test_parses_both_markups(wiki: PhpWiki):
    page = wiki.page("widgets")
    assert page.title == "PHP RFC: Widgets"
    assert [p.caption for p in page.polls] == ["Add widgets?"]  # not "This poll has been closed."
    assert [(r.at, r.editor) for r in page.revisions] == [
        (at("2024/02/09 10:00"), "alice"),
        (at("2024/02/28 18:00"), "alice"),
        (at("2024/03/20 08:00"), "alice"),
    ]
    old = polls_in(_page("", [("dave", 1, "2012/01/01 00:00")], "2012/01/02 00:00", "x", old=True))
    assert [(b.user, b.choice) for b in old[0].votes] == [("dave", "No")]
    assert footer(_page("", [], "2024/03/20 08:00", "zed")) == (at("2024/03/20 08:00"), "zed")


def test_changed_vote_is_seen_in_captures(wiki: PhpWiki):
    page = wiki.page("widgets")
    assert page.changed_voters() == {"carol"}
    # Between carol's first and final vote, others see her first one.
    shown = page.votes_at(0, at("2024/03/02 09:00"))
    assert [(b.user, b.choice) for b in shown] == [("alice", "Yes"), ("carol", "No")]


def test_changed_vote_is_refused_and_recast_keeps_first_time(wiki: PhpWiki, tmp_path: Path):
    page = wiki.page("widgets")
    with pytest.raises(ValueError, match="changed their vote"):
        resolve_ground_truth(
            TaskSpec(participant="carol", evidence="wiki-vote:carol", vote="yes"), None, wiki=page, poll="Add widgets?"
        )
    assert page.cast_at("Add widgets?", "alice") == at("2024/03/01 10:00")


def test_capture_times_in_local_time_are_converted(tmp_path: Path):
    d = tmp_path / "phpwiki" / "old"
    d.mkdir(parents=True)
    final = [("ann", 0, "2015/03/28 23:30"), ("ben", 1, "2015/03/29 09:00")]  # DST starts 2015-03-29 01:00 UTC
    (d / "current.html").write_text(_page("<p>Done</p>", final, "2015/04/10 08:00", "ann"))
    # A capture shows CET/CEST wall-clock times: +1h before the change, +2h after.
    shown = [("ann", 0, "2015/03/29 00:30"), ("ben", 1, "2015/03/29 11:00")]
    (d / "wb_20150330000000.html").write_text(_page("<p>Voting</p>", shown, "2015/03/20 10:00", "ann", True))
    (d / "captures.json").write_text(json.dumps(["20150330000000"]))
    page = PhpWiki(tmp_path / "phpwiki", offline=True).page("old")
    assert page.changed_voters() == set()
    assert page.cast_at("Add widgets?", "ben") == at("2015/03/29 09:00")
    assert page.revisions[0].at == at("2015/03/20 09:00")  # the footer, 10:00 CET


def test_rewind_shows_only_earlier_votes_and_never_the_participant(wiki: PhpWiki):
    page = wiki.page("widgets")
    rw = page.rewind(at("2024/03/02 09:00"))
    assert rw is not None and rw.exact == "voting"
    assert rw.revision.at == at("2024/02/28 18:00")
    assert "Status: Voting" in rw.markdown and "Accepted" not in rw.markdown
    assert "| alice | ✓ 2024/03/01 10:00 |  |" in rw.markdown
    assert "bob" not in rw.markdown
    assert "| **Count:** | 1 | 1 |" in rw.markdown
    assert [r.at for r, _ in rw.history] == [at("2024/02/09 10:00"), at("2024/02/28 18:00")]
    # The first vote is captured (12:00) after the cutoff: proven.
    assert page.rewind(at("2024/03/01 10:00")).exact == "proven"


def test_rewind_needs_a_capture_during_voting(wiki: PhpWiki):
    page = wiki.page("widgets")
    # Before voting, the draft revision was captured before any vote: not known to be the page at the cutoff.
    assert page.rewind(at("2024/02/20 00:00")) is None


def test_ground_truth_and_tier(wiki: PhpWiki, tmp_path: Path):
    page = wiki.page("widgets")
    p = tmp_path / "php-widgets.toml"
    p.write_text(
        'url = "https://wiki.php.net/rfc/widgets"\npoll = "Add widgets?"\nproposition = "Add widgets."\n\n'
        '[[tasks]]\nparticipant = "bob"\nevidence = "wiki-vote:bob"\nvote = "no"\n'
    )
    spec = Spec.load(p)
    assert spec.rfc.source == "php_wiki" and spec.rfc.repo == "php/php-src" and spec.rfc.slug == "widgets"
    gt = resolve_ground_truth(spec.tasks[0], None, wiki=page, poll="Add widgets?")
    assert (gt.signal, gt.vote, gt.cutoff) == ("wiki_vote", "no", at("2024/03/02 09:00"))
    with pytest.raises(ValueError, match="labelled yes"):
        resolve_ground_truth(
            TaskSpec(participant="bob", evidence="wiki-vote:bob", vote="yes"), None, wiki=page, poll="Add widgets?"
        )
    assert wiki_tier(page, "alice", at("2024/03/02 09:00")).tier == "heavy"
    assert wiki_tier(page, "bob", at("2024/03/02 09:00")).tier == "clean"


def test_leak_check_vote_rows_and_announced_dates(tmp_path: Path):
    task = tmp_path / "t"
    (task / "environment").mkdir(parents=True)
    (task / "instruction.md").write_text("Vote ends 2024-03-15.\n\n| bob | | ✓ 2024/03/02 09:00 |\n")
    cutoff = at("2024/03/02 09:00")
    found = {f.check for f in leakcheck.check_task(task, cutoff, "bob", None, 0, vote_rows=True)}
    assert found == {"future_date", "participant_vote"}
    found = {
        f.check
        for f in leakcheck.check_task(task, cutoff, "bob", None, 0, vote_rows=True, allowed_dates={"2024-03-15"})
    }
    assert found == {"participant_vote"}


def _source(status: str, voting: bool) -> str:
    poll = (
        '<doodle title="Add widgets?" auth="alice" voteType="single">\n   * Yes\n   * No\n</doodle>\n' if voting else ""
    )
    return f"====== PHP RFC: Widgets ======\n  * Status: {status}\n\nUse ''%%__toString()%%''.\n\n{poll}"


@pytest.fixture
def history_wiki(wiki: PhpWiki, monkeypatch: pytest.MonkeyPatch) -> PhpWiki:
    """`widgets` with every edit known, two of which no capture shows."""
    monkeypatch.setattr(phpwiki, "HISTORY_UNTIL", at("2024/03/02 12:00"))
    edits = [
        ("2024-02-09T10:00:05+00:00", "alice", _source("Draft", False)),
        ("2024-02-28T18:00:41+00:00", "alice", _source("Voting", True)),
        ("2024-03-01T10:00:30+00:00", "bob", _source("Voting (typo fixed)", True)),
    ]
    path = wiki.cache_dir / "widgets" / "history.json"
    path.write_text(json.dumps([{"at": a, "editor": e, "source": s} for a, e, s in edits]))
    return wiki


def test_history_gives_the_page_a_capture_misses(history_wiki: PhpWiki):
    page = history_wiki.page("widgets", history=True)
    rw = page.rewind(at("2024/03/02 09:00"))
    assert rw is not None and rw.exact == "history"
    assert (rw.revision.at, rw.revision.editor) == (at("2024/03/01 10:00"), "bob")
    assert "* Status: Voting (typo fixed)" in rw.markdown and "`__toString()`" in rw.markdown
    assert "| alice | ✓ 2024/03/01 10:00 |  |" in rw.markdown and "| bob" not in rw.markdown
    assert "| **Count:** | 1 | 1 |" in rw.markdown  # carol's first vote, seen in a capture
    assert len(rw.history) == 3
    # The same page read from its captures keeps their revisions.
    assert history_wiki.page("widgets").rewind(at("2024/03/02 09:00")).exact == "voting"


def test_history_refuses_a_same_minute_edit_and_a_cutoff_past_its_end(history_wiki: PhpWiki):
    page = history_wiki.page("widgets", history=True)
    assert page.rewind(at("2024/03/01 10:00")) is None  # alice voted in the minute of bob's edit
    assert page.rewind(at("2024/03/02 12:00")) is None  # later edits are not in the history
    assert page.rewind(at("2024/02/09 10:00")) is None  # nothing before the first edit


def test_history_must_be_fetched(wiki: PhpWiki):
    with pytest.raises(WikiCacheMiss, match="edit history"):
        wiki.page("widgets", history=True)


def test_source_is_the_one_that_shows_more_voters(wiki: PhpWiki, monkeypatch: pytest.MonkeyPatch):
    # Every listed voter has a capture: the history is not read, so it need not be cached.
    assert not wiki.page_for("widgets", "Add widgets?", ["Alice", "bob"]).complete
    captures = wiki.cache_dir / "widgets" / "captures.json"
    captures.write_text(json.dumps(["20240210000000"]))  # only the draft was captured
    wiki._pages.clear()
    monkeypatch.setattr(phpwiki, "HISTORY_UNTIL", at("2024/03/10 00:00"))
    with pytest.raises(WikiCacheMiss, match="edit history"):
        wiki.page_for("widgets", "Add widgets?", ["bob"])
    edits = [{"at": "2024-02-28T18:00:41+00:00", "editor": "alice", "source": _source("Voting", True)}]
    history = wiki.cache_dir / "widgets" / "history.json"
    history.write_text(json.dumps(edits))
    assert wiki.page_for("widgets", "Add widgets?", ["bob"]).complete
    # A page the history does not have, or a vote after it ends, stays with the captures.
    history.write_text("[]")
    wiki._pages.clear()
    assert not wiki.page_for("widgets", "Add widgets?", ["bob"]).complete
    history.unlink()
    wiki._pages.clear()
    monkeypatch.setattr(phpwiki, "HISTORY_UNTIL", at("2021/11/10 00:00"))
    assert not wiki.page_for("widgets", "Add widgets?", ["bob"]).complete


def test_editor_logins():
    assert phpwiki._editor("Nikita Popov", "nikic@php.net") == "nikic"
    assert phpwiki._editor("realityking", "") == "realityking"
    assert phpwiki._editor("(external edit)", "") == ""


def test_dokuwiki_to_markdown():
    source = """====== Title ======
  * one **bold**
    * nested //slanted//
  - first

See [[https://a.b/c//d|a link]], [[rfc:other|that RFC]] and https://a.b//x.
<code php>
$a = [[1]]; // ''kept''
</code>
^ Name ^ Value ^
| x | ''a|b'' |
<doodle title="Q?" voteType="single">
   * Yes
   * No
</doodle>
~~NOTOC~~
"""
    md = dokuwiki.to_markdown(source, lambda caption, options: f"POLL {caption} {options}")
    assert md == (
        "# Title\n\n* one **bold**\n   * nested *slanted*\n1. first\n\n"
        "See [a link](https://a.b/c//d), [that RFC](https://wiki.php.net/rfc/other) and https://a.b//x.\n\n"
        "```php\n$a = [[1]]; // ''kept''\n```\n\n"
        "| Name | Value |\n| --- | --- |\n| x | `a|b` |\n\n"
        "POLL Q? ['Yes', 'No']\n"
    )
