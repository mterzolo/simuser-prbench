"""Retrieve timestamped public posts; builds replay the same cached API pages offline."""

import hashlib
import re
from datetime import datetime
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, TypeAdapter

from .github import GitHub

THREAD = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/(issues|discussions|pull)/([1-9]\d*)")
FIELDS = "id url createdAt lastEditedAt body author { login }"
PAGE = "pageInfo { hasNextPage endCursor }"


def history_digest(directory: Path) -> str:
    """Hash the numbered archive files in source order (design 0015)."""
    files = list(directory.iterdir())
    if not files or {f.name for f in files} != {f"{i:02}.md" for i in range(1, len(files) + 1)}:
        raise ValueError("expected a contiguous numbered history archive")
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda p: int(p.stem)):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"invalid history file: {path.name}")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def posts(gh: GitHub, url: str):
    match = THREAD.fullmatch(url)
    if not match:
        raise ValueError(f"unsupported discussion source: {url}")
    owner, repo, kind, number = match.groups()
    field = {"issues": "issue", "discussions": "discussion", "pull": "pullRequest"}[kind]
    replies = f"replies(first:100) {{ {PAGE} nodes {{ {FIELDS} }} }}" if kind == "discussions" else ""
    query = (
        """
    query($owner:String!, $name:String!, $number:Int!, $cursor:String) {
      repository(owner:$owner,name:$name) { FIELD(number:$number) {
        FIELDS comments(first:50,after:$cursor) { PAGE nodes { FIELDS REPLIES } }
      } }
    }""".replace("FIELD(", field + "(")
        .replace("REPLIES", replies)
        .replace("FIELDS", FIELDS)
        .replace("PAGE", PAGE)
    )
    params = {"owner": owner, "name": repo, "number": int(number)}
    while True:
        thread = gh.graphql(query, **params)["data"]["repository"][field]
        if "cursor" not in params:
            yield thread
        page = thread["comments"]
        for comment in page["nodes"]:
            yield comment
            if "replies" in comment:
                batch = comment["replies"]
                while True:
                    for reply in batch["nodes"]:
                        yield dict(reply, parent=comment["url"])
                    if not batch["pageInfo"]["hasNextPage"]:
                        break
                    query_replies = (
                        "query($id:ID!, $cursor:String!) { node(id:$id) { ... on DiscussionComment { "
                        f"replies(first:100,after:$cursor) {{ {PAGE} nodes {{ {FIELDS} }} }} }} }} }}"
                    )
                    batch = gh.graphql(query_replies, id=comment["id"], cursor=batch["pageInfo"]["endCursor"])["data"][
                        "node"
                    ]["replies"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        params["cursor"] = page["pageInfo"]["endCursor"]

    if kind == "pull":
        yield from review_posts(gh, thread["id"])


def connection(gh: GitHub, node_id: str, typename: str, field: str, fields: str):
    query = (
        "query($id:ID!, $cursor:String) { node(id:$id) { ... on "
        + typename
        + " { "
        + field
        + "(first:100,after:$cursor) { "
        + PAGE
        + " nodes { "
        + fields
        + " } } } } }"
    )
    params = {"id": node_id}
    while True:
        batch = gh.graphql(query, **params)["data"]["node"][field]
        yield from batch["nodes"]
        if not batch["pageInfo"]["hasNextPage"]:
            return
        params["cursor"] = batch["pageInfo"]["endCursor"]


def review_posts(gh: GitHub, pr_id: str):
    for review in connection(
        gh, pr_id, "PullRequest", "reviews", FIELDS + " submittedAt comments(first:1){totalCount}"
    ):
        submitted = review["submittedAt"]
        if not submitted:
            continue
        yield dict(review, createdAt=submitted)
        if review["comments"]["totalCount"]:
            for note in connection(gh, review["id"], "PullRequestReview", "comments", FIELDS):
                yield dict(note, createdAt=max(submitted, note["createdAt"]), parent=review["url"])


def historical_text(rows, cutoff: datetime):
    lines = []
    for row in sorted(rows, key=lambda r: (datetime.fromisoformat(r["createdAt"]), r["url"])):
        if datetime.fromisoformat(row["createdAt"]) >= cutoff:
            continue
        body = row["body"]
        if row["lastEditedAt"] and datetime.fromisoformat(row["lastEditedAt"]) >= cutoff:
            body = "[Body withheld: edited at or after the cutoff.]"
        author = (row["author"] or {}).get("login", "[deleted account]")
        parent = f" (reply to {row['parent']})" if "parent" in row else ""
        lines.append(f"{row['createdAt']} @{author} {row['url']}{parent}\n{body}")
    if not lines:
        raise ValueError("context thread contains no pre-cutoff records")
    return "\n\n".join(lines)


class ArchivedPost(BaseModel, extra="forbid"):
    """One verbatim source post from a dated export (snake-case fields match contributor JSON)."""

    url: HttpUrl
    author: str
    created_at: AwareDatetime
    last_edited_at: AwareDatetime | None
    body: str
    parent: HttpUrl | None = None


class Archive(BaseModel, extra="forbid"):
    url: HttpUrl
    file: str = Field(pattern=r"^[A-Za-z0-9_-]+\.json$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    def read(self, directory: Path):
        raw = (directory / self.file).read_bytes()
        if hashlib.sha256(raw).hexdigest() != self.sha256:
            raise ValueError(f"archive digest mismatch: {self.file}")
        records = TypeAdapter(list[ArchivedPost]).validate_json(raw)
        if not records or len({p.url for p in records}) != len(records):
            raise ValueError("archive needs unique post permalinks")
        return [
            {
                "url": str(p.url),
                "author": {"login": p.author},
                "createdAt": p.created_at.isoformat(),
                "lastEditedAt": p.last_edited_at.isoformat() if p.last_edited_at else None,
                "body": p.body,
                **({"parent": str(p.parent)} if p.parent else {}),
            }
            for p in records
        ]
