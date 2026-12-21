"""GitHub ingestion via the `gh` CLI, with a content-addressed raw cache.

Every response is written under ``data/raw/github/`` the first time it is
fetched and read from there afterwards. Only `simuser-prbench fetch` uses an online
client; builds read the cache alone, so they are reproducible and a reviewer
can diff exactly what the pipeline saw. Delete a cache file to refetch it.

Requests go through ``gh api`` rather than a Python HTTP client: it reuses the
developer's existing auth, handles GitHub Enterprise hosts, and keeps tokens
out of this codebase.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .models import (
    Comment,
    Edit,
    Reaction,
    Thread,
    TimelineEvent,
)
from .timeutil import parse_ts


class GitHubError(RuntimeError):
    pass


class CacheMiss(GitHubError):
    """An offline client was asked for something not in the raw cache."""


def _iter_json_docs(text: str):
    """`gh api --paginate` prints one JSON document per page back to back."""
    dec = json.JSONDecoder()
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        obj, i = dec.raw_decode(text, i)
        yield obj


class GitHub:
    def __init__(self, cache_dir: Path, offline: bool = False):
        self.cache_dir = Path(cache_dir)
        self.offline = offline

    # ------------------------------------------------------------------ transport
    def _cache_path(self, key: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", key).strip("_")
        if len(safe) > 150:
            safe = safe[:100] + "_" + hashlib.sha256(key.encode()).hexdigest()[:16]
        return self.cache_dir / f"{safe}.json"

    def get(self, path: str, paginate: bool = False):
        cp = self._cache_path(path)
        if cp.exists():
            return json.loads(cp.read_text())
        if self.offline:
            raise CacheMiss(f"not in the raw cache (run `simuser-prbench fetch`): {path}")
        args = ["gh", "api", "-H", "Accept: application/vnd.github+json"]
        if paginate:
            args.append("--paginate")
        args.append(path)
        proc = _run_with_backoff(args)
        if proc.returncode != 0:
            raise GitHubError(f"gh api {path} failed: {proc.stderr.strip()}")
        docs = list(_iter_json_docs(proc.stdout))
        if paginate and docs and isinstance(docs[0], list):
            data = [item for page in docs for item in page]
        elif paginate and docs and isinstance(docs[0], dict) and "items" in docs[0]:
            data = {**docs[0], "items": [it for d in docs for it in d["items"]]}
        else:
            data = docs[0] if docs else None
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(json.dumps(data, indent=1, sort_keys=True))
        return data

    def graphql(self, query: str, **variables):
        key = "graphql_" + hashlib.sha256((query + json.dumps(variables, sort_keys=True)).encode()).hexdigest()[:24]
        cp = self._cache_path(key)
        if cp.exists():
            return json.loads(cp.read_text())
        if self.offline:
            raise CacheMiss(f"not in the raw cache (run `simuser-prbench fetch`): graphql {variables}")
        args = ["gh", "api", "graphql", "-f", f"query={query}"]
        for k, v in variables.items():
            args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
        proc = _run_with_backoff(args)
        if proc.returncode != 0:
            raise GitHubError(f"graphql failed: {proc.stderr.strip()}")
        data = json.loads(proc.stdout)
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(json.dumps(data, indent=1, sort_keys=True))
        return data

    # ------------------------------------------------------------------ threads
    def _reactions(self, path: str, summary: dict | None) -> list[Reaction]:
        if summary is not None and not summary.get("total_count"):
            return []
        raw = self.get(path, paginate=True) or []
        return [
            Reaction(
                user=r["user"]["login"] if r.get("user") else "ghost",
                user_id=(r.get("user") or {}).get("id"),
                content=r["content"],
                created_at=parse_ts(r["created_at"]),
            )
            for r in raw
        ]

    _EDITS_QUERY = """
    query($id: ID!) {
      node(id: $id) {
        ... on IssueComment { userContentEdits(first: 100) { nodes { editedAt editor { login } diff } } }
        ... on Issue { userContentEdits(first: 100) { nodes { editedAt editor { login } diff } } }
        ... on PullRequest { userContentEdits(first: 100) { nodes { editedAt editor { login } diff } } }
      }
    }"""

    def _edits(self, node_id: str) -> list[Edit]:
        data = self.graphql(self._EDITS_QUERY, id=node_id)
        node = (data.get("data") or {}).get("node") or {}
        nodes = ((node.get("userContentEdits") or {}).get("nodes")) or []
        edits = [
            Edit(
                edited_at=parse_ts(n["editedAt"]),
                editor=(n.get("editor") or {}).get("login"),
                body=n.get("diff"),
            )
            for n in nodes
        ]
        return sorted(edits, key=lambda e: e.edited_at)

    def fetch_thread(self, repo: str, number: int, with_reactions: bool = True) -> Thread:
        issue = self.get(f"repos/{repo}/issues/{number}")
        is_pull = "pull_request" in issue
        raw_comments = self.get(f"repos/{repo}/issues/{number}/comments", paginate=True) or []
        timeline_raw = self.get(f"repos/{repo}/issues/{number}/timeline", paginate=True) or []

        comments: list[Comment] = []
        for c in raw_comments:
            created, updated = parse_ts(c["created_at"]), parse_ts(c["updated_at"])
            comments.append(
                Comment(
                    id=c["id"],
                    author=(c.get("user") or {}).get("login", "ghost"),
                    author_id=(c.get("user") or {}).get("id"),
                    association=c.get("author_association"),
                    created_at=created,
                    updated_at=updated,
                    body=c.get("body") or "",
                    url=c.get("html_url"),
                    reactions=self._reactions(f"repos/{repo}/issues/comments/{c['id']}/reactions", c.get("reactions"))
                    if with_reactions
                    else [],
                    edits=self._edits(c["node_id"]) if (updated - created).total_seconds() > 1 else [],
                )
            )

        if is_pull:
            for r in self.get(f"repos/{repo}/pulls/{number}/reviews", paginate=True) or []:
                if not r.get("submitted_at"):
                    continue
                ts = parse_ts(r["submitted_at"])
                comments.append(
                    Comment(
                        id=r["id"],
                        author=(r.get("user") or {}).get("login", "ghost"),
                        author_id=(r.get("user") or {}).get("id"),
                        association=r.get("author_association"),
                        created_at=ts,
                        updated_at=ts,
                        body=(f"[review: {r.get('state')}]\n\n" + (r.get("body") or "")).strip(),
                        url=r.get("html_url"),
                        kind="review",
                        reviewed_sha=r.get("commit_id"),
                    )
                )
            for rc in self.get(f"repos/{repo}/pulls/{number}/comments", paginate=True) or []:
                comments.append(
                    Comment(
                        id=rc["id"],
                        author=(rc.get("user") or {}).get("login", "ghost"),
                        author_id=(rc.get("user") or {}).get("id"),
                        association=rc.get("author_association"),
                        created_at=parse_ts(rc["created_at"]),
                        updated_at=parse_ts(rc["updated_at"]),
                        body=rc.get("body") or "",
                        url=rc.get("html_url"),
                        kind="review_comment",
                        path=rc.get("path"),
                        reactions=self._reactions(
                            f"repos/{repo}/pulls/comments/{rc['id']}/reactions", rc.get("reactions")
                        )
                        if with_reactions
                        else [],
                    )
                )
        comments.sort(key=lambda c: (c.created_at, c.id))

        timeline: list[TimelineEvent] = []
        for e in timeline_raw:
            ev = e.get("event")
            if ev in (None, "commented", "reviewed", "line-commented", "committed"):
                continue  # these are represented as comments (or not needed)
            ts = e.get("created_at") or e.get("submitted_at")
            if not ts:
                continue
            src = (e.get("source") or {}).get("issue") or {}
            timeline.append(
                TimelineEvent(
                    event=ev,
                    previous_title=(e.get("rename") or {}).get("from"),
                    actor=(e.get("actor") or {}).get("login"),
                    created_at=parse_ts(ts),
                    label=(e.get("label") or {}).get("name"),
                    state_reason=e.get("state_reason"),
                    source_url=src.get("html_url"),
                    source_number=src.get("number"),
                    source_repo=(src.get("repository") or {}).get("full_name"),
                    source_title=src.get("title"),
                    commit_id=e.get("commit_id"),
                )
            )
        timeline.sort(key=lambda t: t.created_at)

        created = parse_ts(issue["created_at"])
        body_edits = []
        if issue.get("node_id"):
            body_edits = self._edits(issue["node_id"])

        return Thread(
            source="github",
            repo=repo,
            number=number,
            kind="pull" if is_pull else "issue",
            url=issue["html_url"],
            title=issue["title"],
            author=(issue.get("user") or {}).get("login", "ghost"),
            author_id=(issue.get("user") or {}).get("id"),
            author_association=issue.get("author_association"),
            created_at=created,
            body=issue.get("body") or "",
            body_edits=body_edits,
            body_reactions=self._reactions(f"repos/{repo}/issues/{number}/reactions", issue.get("reactions"))
            if with_reactions
            else [],
            comments=comments,
            timeline=timeline,
            final_state=issue["state"],
            final_state_reason=issue.get("state_reason"),
            final_labels=[lb["name"] for lb in issue.get("labels", [])],
            closed_at=parse_ts(issue["closed_at"]) if issue.get("closed_at") else None,
            closed_by=(issue.get("closed_by") or {}).get("login"),
        )

    # ------------------------------------------------------------------ repo state
    def revision_diff(self, repo: str, number: int, base: str, head: str, cutoff: datetime) -> str:
        """Cache the complete Git tree diff between a verified fork point and PR revision."""
        commits = self.get(f"repos/{repo}/pulls/{number}/commits", paginate=True)
        version = next((c for c in commits if c["sha"] == head), None)
        if version is None or parse_ts(version["commit"]["committer"]["date"]) > cutoff:
            raise ValueError(f"{head} is not a verifiable PR revision at the observation time")
        comparison = self.get(f"repos/{repo}/compare/{base}...{head}")
        if comparison["merge_base_commit"]["sha"] != base or base == head:
            raise ValueError("base_sha must be the historical diff base, an ancestor of head_sha")
        path = self._cache_path(f"git-diff-v1/{repo}/{base}/{head}")
        if path.exists():
            return json.loads(path.read_text())
        if self.offline:
            raise CacheMiss(f"Missing revision diff for {head}; run fetch")
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "--quiet", "--bare", tmp], check=True)
            git = ["git", "-C", tmp]
            subprocess.run(
                [*git, "fetch", "--quiet", "--no-tags", "--depth=1", f"https://github.com/{repo}.git", base, head],
                check=True,
            )
            patch = subprocess.check_output(
                [
                    *git,
                    "diff",
                    "--no-color",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-renames",
                    "--binary",
                    "--full-index",
                    base,
                    head,
                    "--",
                ]
            ).decode("utf-8")
        if not patch:
            raise ValueError(f"Empty diff for {head}")
        path.write_text(json.dumps(patch))
        return patch

    def commit_before(self, repo: str, before: datetime, branch: str | None = None) -> dict:
        """Last commit on the default branch strictly before `before`."""
        if branch is None:
            branch = self.get(f"repos/{repo}")["default_branch"]
        # `until` is inclusive; subtract a second to keep the comparison strict.
        until = before.timestamp() - 1
        until_iso = datetime.fromtimestamp(until, tz=before.tzinfo).strftime("%Y-%m-%dT%H:%M:%SZ")
        commits = self.get(f"repos/{repo}/commits?sha={branch}&until={until_iso}&per_page=1")
        if not commits:
            raise GitHubError(f"no commit on {repo}@{branch} before {before}")
        c = commits[0]
        return {
            "sha": c["sha"],
            "branch": branch,
            "date": c["commit"]["committer"]["date"],
            "message": c["commit"]["message"].splitlines()[0],
        }


def _run_with_backoff(args: list[str], attempts: int = 4) -> subprocess.CompletedProcess:
    """Run a `gh` command, backing off and retrying on rate-limit errors."""
    for i in range(attempts):
        proc = subprocess.run(args, check=False, capture_output=True, text=True)
        if proc.returncode == 0 or "rate limit" not in proc.stderr.lower() or i == attempts - 1:
            return proc
        time.sleep(30 * (i + 1))
    return proc
