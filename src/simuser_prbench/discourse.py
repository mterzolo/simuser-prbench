"""Discourse forum topics as threads (docs/design/0014-decision-snapshots-and-new-communities.md).

A project that reviews proposals on a forum keeps their text in a Git
repository. A topic becomes a thread of that repository, numbered by its
topic id, so the forge and the checkouts work as they do for a GitHub issue.

Topics are read through Discourse's public JSON API, which returns each post's
Markdown source. Edit history is not public: a post's `version` says whether it
was edited and `updated_at` when it last was, so a post edited after a cutoff
has no recoverable text there.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .models import Comment, Thread
from .timeutil import parse_ts

TOPIC_URL = re.compile(r"https://(?P<host>[a-z0-9.-]+)/t/(?:[^/]+/)?(?P<id>[1-9][0-9]*)/?$")
# The repository that holds the proposals reviewed on each forum.
FORUM_REPOS = {"forums.swift.org": "swiftlang/swift-evolution"}

USER_AGENT = "simuser-prbench"
# Posts per request, the API's own page size.
PAGE = 20
# Discourse's type for a post written by a person; the others are notices such as "closed this topic".
REGULAR_POST = 1

_QUOTE = re.compile(r'\[quote="?([^,"\]]*)[^\]]*\]\n?(.*?)\n?\[/quote\]', re.DOTALL)


class DiscourseError(RuntimeError):
    pass


class DiscourseCacheMiss(DiscourseError):
    """An offline client was asked for something not in the raw cache."""


def markdown(raw: str) -> str:
    """A post's source with Discourse's quote tags as Markdown quotes."""

    def quote(m: re.Match) -> str:
        who, text = m.group(1).strip(), m.group(2)
        lines = [f"@{who} wrote:", "", *text.splitlines()] if who else text.splitlines()
        return "\n".join(f"> {line}".rstrip() for line in lines) + "\n"

    while _QUOTE.search(raw):
        raw = _QUOTE.sub(quote, raw)
    return raw


class Discourse:
    """A cached reader of public Discourse topics."""

    def __init__(self, cache_dir: Path, offline: bool = False, delay: float = 0.5):
        self.cache_dir = Path(cache_dir)
        self.offline = offline
        self.delay = delay

    def _get(self, host: str, path: str, name: str) -> dict:
        cached = self.cache_dir / host / f"{name}.json"
        if cached.exists():
            return json.loads(cached.read_text())
        if self.offline:
            raise DiscourseCacheMiss(f"not in the raw cache (run `simuser-prbench fetch`): https://{host}{path}")
        data = json.loads(_http(f"https://{host}{path}"))
        time.sleep(self.delay)
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(data, indent=1, sort_keys=True))
        return data

    def fetch_topic(self, host: str, topic: int) -> Thread:
        head = self._get(host, f"/t/{topic}.json?include_raw=true", f"topic_{topic}")
        posts = {p["id"]: p for p in head["post_stream"]["posts"]}
        missing = [i for i in head["post_stream"]["stream"] if i not in posts]
        for n, start in enumerate(range(0, len(missing), PAGE), start=1):
            ids = "&".join(f"post_ids[]={i}" for i in missing[start : start + PAGE])
            page = self._get(host, f"/t/{topic}/posts.json?{ids}&include_raw=true", f"topic_{topic}_posts_{n}")
            posts |= {p["id"]: p for p in page["post_stream"]["posts"]}
        ordered = sorted((p for p in posts.values() if p["post_type"] == REGULAR_POST), key=lambda p: p["post_number"])
        comments = [_comment(host, topic, p) for p in ordered]
        if not comments or ordered[0]["post_number"] != 1:
            raise DiscourseError(f"https://{host}/t/{topic}: no opening post")
        first = comments[0]
        return Thread(
            source="discourse",
            repo=FORUM_REPOS[host],
            number=topic,
            kind="issue",
            url=f"https://{host}/t/{head['slug']}/{topic}",
            title=head["title"],
            author=first.author,
            author_id=first.author_id,
            created_at=first.created_at,
            body=first.body,
            body_updated_at=first.updated_at,
            # Mailing-list imports are not numbered in time order.
            comments=sorted(comments[1:], key=lambda c: (c.created_at, c.id)),
            final_state="open",
        )

    def first_post(self, host: str, topic: int) -> Comment:
        """A topic's opening post, as a comment: the evidence of an announced decision."""
        t = self.fetch_topic(host, topic)
        return Comment(
            id=topic,
            author=t.author,
            author_id=t.author_id,
            created_at=t.created_at,
            updated_at=t.body_updated_at or t.created_at,
            body=t.body,
            url=t.url,
        )


def _comment(host: str, topic: int, p: dict) -> Comment:
    created = parse_ts(p["created_at"])
    return Comment(
        id=p["id"],
        author=p["username"],
        author_id=p["user_id"],
        created_at=created,
        # `updated_at` also moves on maintenance; `version` counts real revisions.
        updated_at=parse_ts(p["updated_at"]) if p["version"] > 1 else created,
        body=markdown(p["raw"]),
        url=f"https://{host}/t/{topic}/{p['post_number']}",
    )


def _http(url: str, attempts: int = 5) -> str:
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            gone = isinstance(e, urllib.error.HTTPError) and e.code in (403, 404, 410)
            if gone or i == attempts - 1:
                raise DiscourseError(f"GET {url}: {e}") from e
        time.sleep(10 * (i + 1))
    raise DiscourseError(f"GET {url}")
