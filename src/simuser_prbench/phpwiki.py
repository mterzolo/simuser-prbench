"""PHP RFCs from wiki.php.net, rewound to a cutoff
(docs/design/0006-php-rfcs-and-the-wiki-asset.md).

A PHP RFC is a DokuWiki page whose vote is a table on the same page (the
doodle plugin). Old revisions need a wiki login, so the page's history comes
from Wayback Machine captures: each capture's footer ("Last modified: <time>
by <editor>") names the revision it shows. Votes come from the current page,
whose vote table stores each vote's time; captures taken during voting add
the earlier state of any vote that was changed.

Like `github.py`, every response is cached under ``data/raw/phpwiki/`` by
`simuser-prbench fetch`, and builds read the cache alone. A page's
``captures.json`` lists the captures that were fetched, so a build reads the
same set every time.

Times on the wiki are minute-precision. The current page shows UTC (its
footer carries the offset, `+0000`). Captures taken up to mid-2017 show the
server's local time, Central European (UTC+1, UTC+2 in summer): a capture's
votes are exactly 1 or 2 hours later than the same votes on the current page.
`capture_is_local` and `to_utc` convert each capture's times to UTC.
"""

from __future__ import annotations

import html as htmllib
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from markdownify import markdownify

WIKI = "https://wiki.php.net"
WAYBACK = "https://web.archive.org"
USER_AGENT = "simuser-prbench (research; wiki.php.net RFC snapshots)"
# Captures are fetched up to this long after the last vote, to see the page
# during voting and the edit that closed it.
CAPTURE_HORIZON = timedelta(days=60)

# The wiki shows Central European time in captures taken before the first
# date and UTC in captures taken from the second; between them the offset is
# measured from the capture's votes.
LOCAL_TIME_UNTIL = datetime(2017, 7, 18, tzinfo=UTC)
UTC_FROM = datetime(2017, 10, 28, tzinfo=UTC)
LOCAL_TZ = ZoneInfo("Europe/Berlin")

_SLUG = re.compile(r"^https://wiki\.php\.net/rfc/([A-Za-z0-9_.:-]+)/?$")
_FOOTER = re.compile(
    r"Last modified:\s*(?:<time datetime=\"([^\"]+)\">)?\s*(\d{4}/\d\d/\d\d \d\d:\d\d)\s*(?:</time>)?\s*"
    r"(?:by\s*(?:<[^>]+>\s*)*([^\s<()]+))?",
    flags=re.IGNORECASE,
)
_FORM = re.compile(r"<form\b[^>]*doodle__form.*?</form>", flags=re.DOTALL)
_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", flags=re.DOTALL)
_CELL = re.compile(r"<t([dh])\b([^>]*)>(.*?)</t[dh]>", flags=re.DOTALL)
_VOTE_TIME = re.compile(r'success\.png"[^>]*title="(\d{4}/\d\d/\d\d \d\d:\d\d)"')
_PEOPLE = re.compile(r"people\.php\.net/(?:user\.php\?username=)?([^\"/&]+)")
_PAREN_LOGIN = re.compile(r"\(([A-Za-z0-9_.-]+)\)\s*$")


class WikiError(RuntimeError):
    pass


class WikiCacheMiss(WikiError):
    """An offline client was asked for something not in the raw cache."""


def slug_of(url: str) -> str:
    m = _SLUG.match(url)
    if not m:
        raise ValueError(f"not a wiki.php.net RFC URL: {url}")
    return m.group(1)


def wiki_time(s: str) -> datetime:
    return datetime.strptime(s, "%Y/%m/%d %H:%M").replace(tzinfo=UTC)


def wayback_time(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=UTC)


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment).replace("&nbsp", " "))).strip()


def choice_kind(field_name: str) -> str | None:
    """A vote table column read as yes, no or abstain; None for any other option."""
    f = field_name.strip().lower()
    if f in ("yes", "y", "accept", "for") or f.startswith("yes"):
        return "yes"
    if f in ("no", "n", "decline", "against") or f.startswith("no"):
        return "no"
    if "abstain" in f:
        return "abstain"
    return None


def norm_caption(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


# --------------------------------------------------------------------------- parsing


@dataclass(frozen=True)
class Ballot:
    user: str
    choice: str  # the column's label, e.g. "Yes"
    at: datetime


@dataclass
class Poll:
    caption: str
    fields: list[str]
    votes: list[Ballot]

    @property
    def key(self) -> str:
        return norm_caption(self.caption)


def parse_poll(form: str) -> Poll:
    """One doodle form: caption, option columns and voter rows. Handles the
    plugin's older `<table class="inline">` markup and its newer
    `doodle__results` markup."""
    caption, fields, votes = "", [], []
    for row in _ROW.findall(form):
        cells = _CELL.findall(row)
        if not cells:
            continue
        texts = [_text(c[2]) for c in cells]
        if "title_caption" in row or (len(cells) == 1 and cells[0][0] == "h"):
            caption = caption or texts[0]  # a later title row says the poll is closed
            continue
        if texts and texts[0].lower().startswith("real name"):
            fields = texts[1:]
            continue
        if not any("success.png" in c[2] for c in cells[1:]):
            continue  # a count row, or a voter row with no option ticked
        m = _PEOPLE.search(cells[0][2])
        if m:
            user = htmllib.unescape(m.group(1))
        else:
            name = texts[0]
            p = _PAREN_LOGIN.search(name)
            user = p.group(1) if p else name
        for i, (_, _, cell) in enumerate(cells[1:]):
            t = _VOTE_TIME.search(cell)
            if t:
                choice = fields[i] if i < len(fields) else str(i)
                votes.append(Ballot(user=user, choice=choice, at=wiki_time(t.group(1))))
    return Poll(caption=caption, fields=fields, votes=votes)


def polls_in(html: str) -> list[Poll]:
    return [parse_poll(f) for f in _FORM.findall(html)]


def footer(html: str) -> tuple[datetime, str] | None:
    """The revision a rendered page shows: (edit time, editor), the time as shown."""
    m = _FOOTER.search(re.sub(r"\s+", " ", html))
    if not m:
        return None
    if m.group(1):  # newer templates give the time with its UTC offset; kept to the minute, like the votes
        at = datetime.fromisoformat(m.group(1).replace("+0000", "+00:00")).astimezone(UTC).replace(second=0)
    else:
        at = wiki_time(m.group(2))
    return at, (m.group(3) or "")


def to_utc(shown: datetime, local: bool) -> datetime:
    """A time as a capture displays it, in UTC. `shown` carries the wall-clock time with a UTC tzinfo."""
    if not local:
        return shown
    return shown.replace(tzinfo=LOCAL_TZ).astimezone(UTC)


def capture_is_local(
    captured: datetime, shown: list[tuple[Ballot, tuple[str, str]]], final: dict[tuple[str, str], Ballot]
) -> bool | None:
    """Whether a capture displays Central European time (True) or UTC (False);
    None if unknown. By the capture's date, checked against the votes it shares
    with the final page (`final` maps (poll key, voter) to the final vote)."""

    def matches(local: bool) -> int:
        return sum(
            1
            for b, key in shown
            if (f := final.get(key)) is not None and f.choice == b.choice and to_utc(b.at, local) == f.at
        )

    shared = sum(1 for b, key in shown if (f := final.get(key)) is not None and f.choice == b.choice)
    if captured < LOCAL_TIME_UNTIL:
        rule: bool | None = True
    elif captured >= UTC_FROM:
        rule = False
    else:
        rule = None
    if not shared:
        return rule
    best = max((True, False), key=matches)
    if matches(best) * 2 <= shared or (rule is not None and best != rule):
        return None  # the capture's times fit neither clock, or contradict its date: not used
    return best


def article(html: str) -> str:
    """The page's content: the `<div class="page ...">` element, found by div depth."""
    m = re.search(r'<div class="page[ "]', html)
    if not m:
        raise WikiError("no page content")
    i, depth = m.start(), 0
    for t in re.finditer(r"<(/?)div\b", html[i:]):
        depth += -1 if t.group(1) else 1
        if depth == 0:
            return html[i : i + t.end() + 5]
    raise WikiError("unterminated page div")


def title_of(html: str) -> str:
    m = re.search(r"<h1\b[^>]*>(.*?)</h1>", article(html), flags=re.DOTALL)
    return _text(m.group(1)) if m else ""


# --------------------------------------------------------------------------- the page


@dataclass
class Revision:
    at: datetime  # edit time, from the footer
    editor: str
    html: str  # the article element of the first capture that shows it
    captured: list[datetime] = field(default_factory=list)  # when captures showing it were taken


@dataclass
class Rewound:
    """The page as of a cutoff."""

    revision: Revision
    history: list[tuple[Revision, str]]  # (revision, Markdown), oldest first; the last is `revision`
    markdown: str
    exact: str  # "proven": captured at or after the cutoff; "voting": captured during voting, before it
    votes_shown: int


@dataclass
class WikiPage:
    slug: str
    title: str
    polls: list[Poll]  # from the current page: every final vote with its time
    revisions: list[Revision]  # known revisions, oldest first
    events: dict[int, list[Ballot]]  # per poll index: every vote state seen, final and in captures
    current_revision: tuple[datetime, str] | None = None

    @property
    def url(self) -> str:
        return f"{WIKI}/rfc/{self.slug}"

    @property
    def page_name(self) -> str:
        """The page's name in the forge wiki (`rfc-<slug>`)."""
        return "rfc-" + re.sub(r"[^A-Za-z0-9_-]+", "-", self.slug)

    def poll(self, caption: str) -> tuple[int, Poll]:
        want = norm_caption(caption)
        for i, p in enumerate(self.polls):
            if p.key == want:
                return i, p
        raise KeyError(f"no vote table '{caption}' on {self.url}")

    def first_vote(self) -> datetime | None:
        times = [b.at for p in self.polls for b in p.votes]
        return min(times) if times else None

    def final_vote(self, caption: str, user: str) -> Ballot:
        _, p = self.poll(caption)
        mine = [b for b in p.votes if b.user.lower() == user.lower()]
        if len(mine) != 1:
            raise KeyError(f"{user} has {len(mine)} votes in '{caption}' on {self.url}")
        return mine[0]

    def changed_voters(self) -> set[str]:
        """Voters whose choice in some table was seen as another choice during voting."""
        out = set()
        for i, p in enumerate(self.polls):
            final = {b.user.lower(): b.choice for b in p.votes}
            for b in self.events.get(i, []):
                if b.user.lower() in final and final[b.user.lower()] != b.choice:
                    out.add(b.user.lower())
        return out

    def cast_at(self, caption: str, user: str) -> datetime:
        """When `user` first cast their final choice: a vote cast again with the
        same choice keeps the earlier time, seen in a capture."""
        i, _ = self.poll(caption)
        final = self.final_vote(caption, user)
        return min(
            b.at
            for b in [final, *self.events.get(i, [])]
            if b.user.lower() == user.lower() and b.choice == final.choice
        )

    def editors_before(self, cutoff: datetime) -> list[str]:
        return [r.editor for r in self.revisions if r.at < cutoff]

    # ------------------------------------------------------------- rewinding
    def votes_at(self, index: int, cutoff: datetime, exclude: set[str]) -> list[Ballot]:
        """Each voter's latest vote state strictly before `cutoff`, without `exclude`."""
        latest: dict[str, Ballot] = {}
        for b in sorted(self.events.get(index, []), key=lambda b: (b.at, b.user.lower(), b.choice)):
            if b.at < cutoff and b.user.lower() not in exclude:
                latest[b.user.lower()] = b
        return sorted(latest.values(), key=lambda b: b.user.lower())

    def revision_at(self, cutoff: datetime) -> tuple[Revision, str] | None:
        """The latest known revision before `cutoff`, and how it is known to be
        the page at the cutoff; None if no capture shows that.

        * proven: a capture taken at or after the cutoff shows it;
        * voting: a capture taken during voting (at or after the first vote) and
          before the cutoff shows it, and no later revision is known before the
          cutoff. An edit between that capture and the cutoff would be missed.
        """
        before = [r for r in self.revisions if r.at < cutoff]
        if not before:
            return None
        rev = before[-1]
        if any(c >= cutoff for c in rev.captured):
            return rev, "proven"
        first = self.first_vote()
        if first and any(first <= c < cutoff for c in rev.captured):
            return rev, "voting"
        return None

    def rewind(self, cutoff: datetime, exclude: set[str]) -> Rewound | None:
        """The page and its known history as of `cutoff`, never showing a vote
        by anyone in `exclude`. Each revision's vote tables hold the votes cast
        before it was replaced, or before the cutoff for the last one."""
        got = self.revision_at(cutoff)
        if got is None:
            return None
        rev, exact = got
        shown = [r for r in self.revisions if r.at <= rev.at]
        history = []
        votes_shown = 0
        for i, r in enumerate(shown):
            until = shown[i + 1].at if i + 1 < len(shown) else cutoff
            md, n = self.render(r, min(until, cutoff), exclude)
            history.append((r, md))
            votes_shown = n
        return Rewound(revision=rev, history=history, markdown=history[-1][1], exact=exact, votes_shown=votes_shown)

    def render(self, rev: Revision, cutoff: datetime, exclude: set[str]) -> tuple[str, int]:
        """A revision as Markdown with its vote tables rebuilt as of `cutoff`."""
        body = rev.html
        body = re.sub(r'<div id="dw__toc".*?</div>\s*</div>\s*</div>', "", body, flags=re.DOTALL)
        tables: list[str] = []
        shown = 0

        def table(m: re.Match) -> str:
            nonlocal shown
            p = parse_poll(m.group(0))
            idx = self._match_poll(p, len(tables))
            fields = p.fields or (self.polls[idx].fields if idx is not None else [])
            votes = self.votes_at(idx, cutoff, exclude) if idx is not None else []
            shown += len(votes)
            tables.append(_poll_markdown(p.caption, fields, votes))
            return f"<p>SIMUSERPOLL{len(tables) - 1}</p>"

        body = _FORM.sub(table, body)
        body = re.sub(r"<form\b.*?</form>", "", body, flags=re.DOTALL)  # section-edit buttons
        body = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)
        md = markdownify(body, heading_style="ATX", code_language="php").strip()
        md = re.sub(r"[ \t]+\n", "\n", md)
        md = re.sub(r"\n{3,}", "\n\n", md)
        for i, t in enumerate(tables):
            md = md.replace(f"SIMUSERPOLL{i}", t)
        return md + "\n", shown

    def _match_poll(self, p: Poll, position: int) -> int | None:
        for i, q in enumerate(self.polls):
            if q.key and q.key == p.key:
                return i
        return position if position < len(self.polls) else None


def _poll_markdown(caption: str, fields: list[str], votes: list[Ballot]) -> str:
    head = "| Real name | " + " | ".join(fields) + " |"
    sep = "| --- |" + " --- |" * len(fields)
    rows = []
    for b in votes:
        cells = [f"✓ {b.at.strftime('%Y/%m/%d %H:%M')}" if f == b.choice else "" for f in fields]
        rows.append(f"| {b.user} | " + " | ".join(cells) + " |")
    count = "| **Count:** | " + " | ".join(str(sum(b.choice == f for b in votes)) for f in fields) + " |"
    return "\n".join([f"**{caption}**", "", head, sep, count, *rows])


# --------------------------------------------------------------------------- fetching


class PhpWiki:
    """A cached reader of wiki.php.net pages and their Wayback captures."""

    def __init__(self, cache_dir: Path, offline: bool = False, delay: float = 1.0):
        self.cache_dir = Path(cache_dir)
        self.offline = offline
        self.delay = delay
        self._pages: dict[str, WikiPage] = {}

    def _dir(self, slug: str) -> Path:
        return self.cache_dir / re.sub(r"[^A-Za-z0-9_.-]+", "_", slug)

    def _get(self, url: str, path: Path) -> str:
        if path.exists():
            return path.read_text(errors="replace")
        if self.offline:
            raise WikiCacheMiss(f"not in the raw cache (run `simuser-prbench fetch`): {url}")
        text = _http(url)
        time.sleep(self.delay)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return text

    def fetch(self, slug: str) -> WikiPage:
        """Fetch the current page, the capture listing and every capture up to
        `CAPTURE_HORIZON` after the last vote, and record which were used."""
        d = self._dir(slug)
        manifest = d / "captures.json"
        if not manifest.exists():
            if self.offline:
                raise WikiCacheMiss(f"not in the raw cache (run `simuser-prbench fetch`): {slug}")
            current = self._get(f"{WIKI}/rfc/{slug}", d / "current.html")
            last = max((b.at for p in polls_in(current) for b in p.votes), default=None)
            if last is None:
                raise WikiError(f"{slug}: no votes on the current page")
            listing = self._get(
                f"{WAYBACK}/cdx/search/cdx?url=wiki.php.net/rfc/{slug}&output=json"
                "&filter=statuscode:200&collapse=digest&fl=timestamp",
                d / "cdx.json",
            )
            rows = json.loads(listing or "[]")[1:]
            stamps = [r[0] for r in rows if wayback_time(r[0]) <= last + CAPTURE_HORIZON]
            for ts in stamps:
                self._get(f"{WAYBACK}/web/{ts}id_/{WIKI}/rfc/{slug}", d / f"wb_{ts}.html")
            manifest.write_text(json.dumps(stamps, indent=1) + "\n")
        return self.page(slug)

    def page(self, slug: str) -> WikiPage:
        if slug in self._pages:
            return self._pages[slug]
        d = self._dir(slug)
        if not (d / "captures.json").exists():
            if self.offline:
                raise WikiCacheMiss(f"not in the raw cache (run `simuser-prbench fetch`): {slug}")
            return self.fetch(slug)
        current = (d / "current.html").read_text(errors="replace")
        polls = polls_in(current)
        final = {(p.key, b.user.lower()): b for p in polls for b in p.votes}
        events: dict[int, set[Ballot]] = {i: set(p.votes) for i, p in enumerate(polls)}
        revisions: dict[datetime, Revision] = {}
        for ts in json.loads((d / "captures.json").read_text()):
            f = d / f"wb_{ts}.html"
            if not f.exists():
                continue
            html = f.read_text(errors="replace")
            foot = footer(html)
            if foot is None:
                continue
            try:
                body = article(html)
            except WikiError:
                continue
            captured = wayback_time(ts)
            shown = [(b, (cp.key, b.user.lower())) for cp in polls_in(html) for b in cp.votes]
            local = capture_is_local(captured, shown, final)
            if local is None:
                continue
            at, editor = foot
            if "<time datetime" not in html:  # an older footer shows the capture's clock
                at = to_utc(at, local)
            rev = revisions.setdefault(at, Revision(at=at, editor=editor, html=body))
            rev.captured.append(captured)
            for b, (key, _) in shown:
                for i, p in enumerate(polls):
                    if p.key == key:
                        events[i].add(Ballot(user=b.user, choice=b.choice, at=to_utc(b.at, local)))
        page = WikiPage(
            slug=slug,
            title=title_of(current),
            polls=polls,
            revisions=sorted(revisions.values(), key=lambda r: r.at),
            events={i: sorted(v, key=lambda b: (b.at, b.user.lower())) for i, v in events.items()},
            current_revision=footer(current),
        )
        self._pages[slug] = page
        return page


def _http(url: str, attempts: int = 5) -> str:
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return ""
            if i == attempts - 1:
                raise WikiError(f"GET {url}: {e}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if i == attempts - 1:
                raise WikiError(f"GET {url}: {e}") from e
        time.sleep(10 * (i + 1))
    raise WikiError(f"GET {url}")
