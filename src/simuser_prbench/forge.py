"""Write a Gitea `restore-repo` dump from snapshots.

Why this route (docs/design/0000-initial-setup.md, "Environment"):

* Gitea's GitHub *migration* pulls live data, which includes everything after
  the cutoff. The forge never talks to GitHub.
* Gitea's `dump-repo`/`restore-repo` YAML format preserves original authors
  (as `original_author`), comment timestamps, issue numbers, labels and
  reactions, and can be written directly from the filtered snapshot.
* It does *not* carry reaction timestamps and leaves migrated content owned by
  placeholder "original authors" rather than real accounts. `fixup.py` (run in
  the forge image after restore) links content to local users so "my
  comments" queries work and restores reaction timestamps.

Nothing written here is a secret. Credentials are minted inside the forge
image at build time and handed to the agent container through a shared
volume at runtime (see build_forge.sh / start.sh): one read-only token per
identity the agent may sign in as, and the default identity's token as
`/run/forge/token`.

Field names follow gitea/modules/migration/{issue,comment,reaction,label}.go
(yaml.v3 default naming: lowercased field names unless a yaml tag is set).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml

from .models import Reaction
from .snapshot import Snapshot
from .timeutil import iso

GITEA_USERNAME = re.compile(r"[^A-Za-z0-9_.-]")


@dataclass(frozen=True)
class WikiSeed:
    """A repository wiki with one page: its revisions as (edit time, editor, Markdown), oldest first."""

    page: str
    revisions: list[tuple[datetime, str, str]]


# Names Gitea refuses for an account (models/user/user.go) that a login can equal. GitHub shows
# `ghost` as the author of everything a deleted account wrote.
GITEA_RESERVED = frozenset(
    [
        "api",
        "metrics",
        "v2",
        "assets",
        "attachments",
        "avatar",
        "avatars",
        "repo-avatars",
        "captcha",
        "login",
        "org",
        "repo",
        "user",
        "explore",
        "issues",
        "pulls",
        "milestones",
        "notifications",
        "favicon.ico",
        "manifest.json",
        "robots.txt",
        "sitemap.xml",
        "ssh_info",
        "swagger.v1.json",
        "openapi3.v1.json",
        "ghost",
        "gitea-actions",
    ]
)


def gitea_username(login: str) -> str:
    name = GITEA_USERNAME.sub("-", login).strip("-.") or "ghost"
    return f"{name}-user" if name.lower() in GITEA_RESERVED else name


def _reactions(rs: list[Reaction]) -> list[dict]:
    return [{"user_id": r.user_id or 0, "user_name": gitea_username(r.user), "content": r.content} for r in rs]


def _issue_entry(snap: Snapshot, label_colors: dict[str, str], is_related_pr: bool) -> dict:
    t = snap.thread
    labels = list(t.final_labels)
    if is_related_pr:
        labels.append("kind/pull-request")
    updated = max([t.created_at, *(c.created_at for c in t.comments)])
    return {
        "number": t.number,
        "poster_id": t.author_id or 0,
        "poster_name": gitea_username(t.author),
        "poster_email": "",
        "title": t.title,
        "content": t.body,
        "ref": "",
        "milestone": "",
        "state": t.final_state,
        "is_locked": False,
        "created": iso(t.created_at),
        "updated": iso(updated),
        "closed": iso(t.closed_at) if t.closed_at else None,
        "labels": [{"name": lb, "color": label_colors.get(lb, "ededed"), "description": ""} for lb in labels],
        "reactions": _reactions(t.body_reactions),
        "assignees": [],
    }


def _comment_entries(snap: Snapshot) -> list[dict]:
    t = snap.thread
    out = []
    for i, c in enumerate(t.comments, start=1):
        body = c.body
        if c.kind == "review_comment" and c.path:
            body = f"_Review comment on `{c.path}`_\n\n{body}"
        out.append(
            {
                "issue_index": t.number,
                "index": i,
                "comment_type": "comment",
                "poster_id": c.author_id or 0,
                "poster_name": gitea_username(c.author),
                "poster_email": "",
                "created": iso(c.created_at),
                "updated": iso(c.created_at),
                "content": body,
                "reactions": _reactions(c.reactions),
            }
        )
    return out


def write_forge_seed(
    out_dir: Path,
    repo: str,
    description: str,
    default_branch: str,
    snapshots: list[tuple[Snapshot, bool]],  # (snapshot, is_related_pull_request)
    participant: str,
    label_colors: dict[str, str],
    identities: list[str] | None = None,
    code_repos: list[tuple[str, str, str]] | None = None,  # (owner/name, description, default branch)
    wiki: WikiSeed | None = None,
) -> dict:
    """Write seed/ under out_dir. Returns the fixups manifest (also written).

    `participant` is the default identity; `identities` lists every login that
    gets a token (the default included), for tasks whose steps sign in as
    different people. `code_repos` are restored beside `repo` with their code
    only: no issues, labels or comments. `wiki` becomes `repo`'s wiki, one
    commit per revision (docs/design/0010-php-rfcs-and-the-wiki-asset.md).
    """
    owner, name = repo.split("/")
    dump = out_dir / "seed" / "dump" / owner / name
    (dump / "comments").mkdir(parents=True, exist_ok=True)

    def dump_yaml(path: Path, data) -> None:
        path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=10_000))

    dump_yaml(
        dump / "repo.yml",
        {
            "name": name,
            "owner": owner,
            "description": description,
            "website": "",
            "original_url": "",  # blank: no pointer back to the live repo
            "is_private": False,
            "default_branch": default_branch,
            "issues": True,
            "labels": True,
            "comments": True,
            "milestones": False,
            "releases": False,
            "pulls": False,
            "wiki": False,
        },
    )

    all_labels = sorted(
        {lb for s, is_pr in snapshots for lb in s.thread.final_labels}
        | ({"kind/pull-request"} if any(p for _, p in snapshots) else set())
    )
    dump_yaml(
        dump / "label.yml",
        [
            {
                "name": lb,
                "color": label_colors.get(lb, "ededed"),
                "description": "",
                "exclusive": False,
                "archived": False,
            }
            for lb in all_labels
        ],
    )
    dump_yaml(dump / "issue.yml", [_issue_entry(s, label_colors, is_pr) for s, is_pr in snapshots])
    for s, _ in snapshots:
        entries = _comment_entries(s)
        if entries:
            dump_yaml(dump / "comments" / f"{s.thread.number}.yml", entries)

    # ---- users and fixups
    users: dict[str, int | None] = {}
    reaction_times = []
    for s, _ in snapshots:
        t = s.thread
        users.setdefault(t.author, t.author_id)
        for r in t.body_reactions:
            users.setdefault(r.user, r.user_id)
            reaction_times.append(
                {
                    "issue": t.number,
                    "comment_created": None,
                    "comment_poster": None,
                    "user": gitea_username(r.user),
                    "content": r.content,
                    "created": iso(r.created_at),
                }
            )
        for c in t.comments:
            users.setdefault(c.author, c.author_id)
            for r in c.reactions:
                users.setdefault(r.user, r.user_id)
                reaction_times.append(
                    {
                        "issue": t.number,
                        "comment_created": iso(c.created_at),
                        "comment_poster": gitea_username(c.author),
                        "user": gitea_username(r.user),
                        "content": r.content,
                        "created": iso(r.created_at),
                    }
                )
    code_repos = code_repos or []
    for full, desc, branch in code_repos:
        c_owner, c_name = full.split("/")
        c_dump = out_dir / "seed" / "dump" / c_owner / c_name
        c_dump.mkdir(parents=True, exist_ok=True)
        dump_yaml(
            c_dump / "repo.yml",
            {
                "name": c_name,
                "owner": c_owner,
                "description": desc,
                "website": "",
                "original_url": "",
                "is_private": False,
                "default_branch": branch,
                "issues": False,
                "labels": False,
                "comments": False,
                "milestones": False,
                "releases": False,
                "pulls": False,
                "wiki": False,
            },
        )
        dump_yaml(c_dump / "label.yml", [])

    logins = sorted({participant, *(identities or [])}, key=str.lower)
    for login in logins:
        users.setdefault(login, None)

    # No secrets here: Gitea's internal secrets, the admin password and the
    # identities' API tokens are all generated inside the forge image at build time.
    orgs = sorted({owner, *(full.split("/")[0] for full, _, _ in code_repos)}, key=str.lower)
    accounts = {gitea_username(u) for u in users}
    clash = {u for u in accounts if u.lower() in {o.lower() for o in orgs if o != owner}}
    if clash:
        raise ValueError(f"a forge user would share its name with a repository owner: {sorted(clash)}")
    manifest = {
        "owner": owner,
        "repo": name,
        "default_branch": default_branch,
        "orgs": orgs,
        "code_repos": [full for full, _, _ in code_repos],
        "participant": gitea_username(participant),
        "identities": [gitea_username(u) for u in logins],
        "users": sorted(accounts - {owner}),
        "reactions": reaction_times,
    }
    if wiki:
        manifest["wiki_page"] = wiki.page
        wdir = out_dir / "seed" / "wiki"
        wdir.mkdir(parents=True, exist_ok=True)
        revisions = []
        for i, (at, editor, text) in enumerate(wiki.revisions, start=1):
            name = f"{i:03d}.md"
            (wdir / name).write_text(text)
            revisions.append({"file": name, "editor": editor, "date": iso(at)})
        (wdir / "revisions.json").write_text(json.dumps({"page": wiki.page, "revisions": revisions}, indent=1) + "\n")
    (out_dir / "seed" / "fixups.json").write_text(json.dumps(manifest, indent=1))
    return manifest
