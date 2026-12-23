"""Core data model.

**Thread** objects are a faithful, source-shaped copy of one discussion (a
GitHub issue or PR). They keep every timestamp so a snapshot can be cut at
any instant.

Everything is timezone-aware UTC. Comparisons against a cutoff are always
strict (`ts < cutoff`): an event at exactly the cutoff instant is *after* it,
because the cutoff is defined as the instant the participant acted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Vote = Literal["yes", "no", "abstain"]


class Reaction(BaseModel):
    user: str
    user_id: int | None = None
    content: str  # GitHub reaction name: +1, -1, laugh, confused, heart, hooray, rocket, eyes
    created_at: datetime | None = None  # None when the source does not record it


class Edit(BaseModel):
    """One revision of a body. `body` is the full text *after* this edit."""

    edited_at: datetime
    editor: str | None = None
    body: str | None = None


class Comment(BaseModel):
    reviewed_sha: str | None = None
    id: int
    author: str
    author_id: int | None = None
    association: str | None = None  # MEMBER, CONTRIBUTOR, NONE, ...
    created_at: datetime
    updated_at: datetime
    body: str
    url: str | None = None
    reactions: list[Reaction] = Field(default_factory=list)
    edits: list[Edit] = Field(default_factory=list)  # oldest first; empty if never edited
    kind: Literal["comment", "review", "review_comment"] = "comment"
    path: str | None = None  # file path for inline review comments

    @property
    def edited_after_creation(self) -> bool:
        return (self.updated_at - self.created_at).total_seconds() > 1


class TimelineEvent(BaseModel):
    previous_title: str | None = None
    event: str  # labeled, unlabeled, closed, reopened, cross-referenced, mentioned, ...
    actor: str | None = None
    created_at: datetime
    label: str | None = None
    state_reason: str | None = None
    source_url: str | None = None  # for cross-referenced
    source_number: int | None = None
    source_repo: str | None = None
    source_title: str | None = None
    commit_id: str | None = None


class Thread(BaseModel):
    """A discussion thread: an issue, PR, GitHub Discussion, forum topic, or RFC page."""

    source: str  # github, github_discussion, discourse, php_wiki
    repo: str  # owner/name
    number: int
    kind: Literal["issue", "pull"]
    url: str
    title: str
    author: str
    author_id: int | None = None
    author_association: str | None = None
    created_at: datetime
    body: str
    body_edits: list[Edit] = Field(default_factory=list)
    body_updated_at: datetime | None = None  # last edit, from a source that keeps no public edit history
    body_reactions: list[Reaction] = Field(default_factory=list)
    comments: list[Comment] = Field(default_factory=list)
    timeline: list[TimelineEvent] = Field(default_factory=list)
    # Current (post-everything) state. NEVER copy these into a snapshot directly;
    # snapshot.py recomputes state as of the cutoff from the timeline.
    final_state: str
    final_state_reason: str | None = None
    final_labels: list[str] = Field(default_factory=list)
    closed_at: datetime | None = None
    closed_by: str | None = None

    @property
    def ref(self) -> str:
        if self.source == "php_wiki":  # a wiki page has no number; its address is its name
            return self.url.removeprefix("https://")
        if self.source == "discourse":
            return f"{self.url.split('/')[2]}#{self.number}"
        return f"{self.repo}#{self.number}"

    def comment(self, comment_id: int) -> Comment:
        for c in self.comments:
            if c.id == comment_id:
                return c
        raise KeyError(f"comment {comment_id} not in {self.ref}")
