"""Freeze a thread at the instant just before a participant acted.

Snapshot rules (docs/design/0000-initial-setup.md, "Snapshot"):

1. Everything at or after the cutoff is removed: comments, reactions,
   timeline events, label changes, closed state.
2. Text is restored *as of the cutoff* from edit history. A comment edited
   after the cutoff with no recoverable history is flagged.
3. The target participants' own comments and reactions on *this* thread are
   removed; their activity elsewhere stays. An individual task has one target
   participant; a distribution task has every participant in the spec
   (docs/design/0003-distribution-tasks-top-down-and-bottom-up.md).
4. Quotes of a target participant inside other people's comments are
   redacted, and direct replies to them are dropped.
5. Aggregates such as reaction counts are recomputed from the kept rows,
   never copied from the API (the API's counts are as of *today*).

The output is a plain `Thread` whose `final_*` fields describe the state at
the cutoff, plus an audit log of every redaction for the task README.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime

from pydantic import BaseModel, Field

from .models import Comment, Edit, Thread


class Redaction(BaseModel):
    kind: str  # participant_comment, participant_reaction, quote, reply, after_cutoff, ...
    where: str  # "body", "comment:<id>", "timeline"
    detail: str = ""


class Snapshot(BaseModel):
    thread: Thread
    cutoff: datetime
    participants: list[str] = Field(default_factory=list)
    redactions: list[Redaction] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)  # things a human must look at

    @property
    def participant(self) -> str | None:
        """The single target participant, or None when there are none or several."""
        return self.participants[0] if len(self.participants) == 1 else None

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.redactions:
            out[r.kind] = out.get(r.kind, 0) + 1
        return out


def text_at(body: str, edits: list[Edit], cutoff: datetime) -> tuple[str, str | None]:
    """Return (text as of cutoff, flag or None).

    GitHub's `userContentEdits` lists every revision including the original,
    each carrying the full body after that revision.
    """
    if not edits:
        return body, None
    before = [e for e in edits if e.edited_at < cutoff and e.body is not None]
    if before:
        return before[-1].body or "", None
    if all(e.edited_at < cutoff for e in edits):
        # GitHub has no text for some old revisions, but the live text is the last one's.
        return body, None
    return body, "edit_history_starts_after_cutoff"


_MENTION = re.compile(r"(?<![\w/])@([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))")


def mentions(text: str) -> set[str]:
    return {m.lower() for m in _MENTION.findall(text)}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[`*_>#]", "", s)).strip().lower()


def redact_quotes(text: str, sources: list[str], min_len: int = 20) -> tuple[str, int]:
    """Replace blockquote runs that quote any of `sources` with a placeholder."""
    if not sources:
        return text, 0
    norm_sources = [_norm(s) for s in sources]
    lines = text.splitlines()
    out: list[str] = []
    i, n_redacted = 0, 0
    while i < len(lines):
        if lines[i].lstrip().startswith(">"):
            j = i
            while j < len(lines) and lines[j].lstrip().startswith(">"):
                j += 1
            quoted = _norm(" ".join(lines[i:j]))
            if len(quoted) >= min_len and any(quoted in s or s in quoted for s in norm_sources):
                out.append("> [quoted text removed]")
                n_redacted += 1
            else:
                out.extend(lines[i:j])
            i = j
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out), n_redacted


def state_at(thread: Thread, cutoff: datetime) -> tuple[str, str | None, datetime | None, str | None]:
    state, reason, closed_at, closed_by = "open", None, None, None
    for ev in thread.timeline:
        if ev.created_at >= cutoff:
            break
        if ev.event == "closed":
            state, reason, closed_at, closed_by = "closed", ev.state_reason, ev.created_at, ev.actor
        elif ev.event == "reopened":
            state, reason, closed_at, closed_by = "open", None, None, None
        elif ev.event == "merged":
            state, reason = "closed", "merged"
    return state, reason, closed_at, closed_by


def labels_at(thread: Thread, cutoff: datetime) -> tuple[list[str], list[str]]:
    """Replay label events. Returns (labels at cutoff, labels that could not be dated)."""
    current: list[str] = []
    seen: set[str] = set()
    for ev in thread.timeline:
        if ev.event not in ("labeled", "unlabeled") or not ev.label:
            continue
        seen.add(ev.label)
        if ev.created_at >= cutoff:
            continue
        if ev.event == "labeled" and ev.label not in current:
            current.append(ev.label)
        elif ev.event == "unlabeled" and ev.label in current:
            current.remove(ev.label)
    undated = [lb for lb in thread.final_labels if lb not in seen]
    return current, undated


def build_snapshot(
    thread: Thread,
    cutoff: datetime,
    participant: str | Iterable[str] | None,
) -> Snapshot:
    """Cut `thread` at `cutoff`, removing the activity of `participant`: one handle, several, or none."""
    if participant is None:
        targets: list[str] = []
    elif isinstance(participant, str):
        targets = [participant]
    else:
        targets = list(participant)
    whos = {p.lower() for p in targets}
    red: list[Redaction] = []
    flags: list[str] = []

    if thread.created_at >= cutoff:
        raise ValueError(f"{thread.ref} was created after the cutoff {cutoff}")

    body, flag = text_at(thread.body, thread.body_edits, cutoff)
    if flag:
        flags.append(f"body: {flag}")

    is_participant_thread = thread.author.lower() in whos

    # ---- participants' own comments (needed for quote/reply detection)
    own = [c for c in thread.comments if c.author.lower() in whos and c.created_at < cutoff]
    own_texts = [c.body for c in own]
    first_own: dict[str, datetime] = {}  # each participant's first comment, for reply detection
    for c in own:
        first_own.setdefault(c.author.lower(), c.created_at)
    if is_participant_thread:
        # Their own opening post is the RFC itself: it stays (the agent must see
        # what is being decided) but is flagged, because it states their stance.
        flags.append("participant_authored_thread")

    kept: list[Comment] = []
    for c in thread.comments:
        where = f"comment:{c.id}"
        if c.created_at >= cutoff:
            red.append(Redaction(kind="after_cutoff", where=where))
            continue
        if c.author.lower() in whos:
            red.append(Redaction(kind="participant_comment", where=where, detail=f"{len(c.body)} chars"))
            continue
        text, flag = text_at(c.body, c.edits, cutoff)
        if flag:
            flags.append(f"{where}: {flag}")
        elif c.edited_after_creation and not c.edits and c.updated_at >= cutoff:
            # Edited at or after the cutoff with no history: the text shown may carry hindsight.
            flags.append(f"{where}: edited at {c.updated_at.isoformat()} (after cutoff) and no edit history")
        if own:
            mentioned = mentions(text)
            if any(p in mentioned and c.created_at > first for p, first in first_own.items()):
                red.append(Redaction(kind="reply_to_participant", where=where))
                continue
            text, n = redact_quotes(text, own_texts)
            if n:
                red.append(Redaction(kind="quote_of_participant", where=where, detail=f"{n} block(s)"))
        reactions = []
        for r in c.reactions:
            if r.created_at is None:
                flags.append(f"{where}: reaction by {r.user} has no timestamp; dropped")
                continue
            if r.created_at >= cutoff:
                continue
            if r.user.lower() in whos:
                red.append(Redaction(kind="participant_reaction", where=where, detail=r.content))
                continue
            reactions.append(r)
        kept.append(
            c.model_copy(update={"body": text, "reactions": reactions, "edits": [], "updated_at": c.created_at})
        )

    body_reactions = []
    for r in thread.body_reactions:
        if r.created_at is None or r.created_at >= cutoff:
            continue
        if r.user.lower() in whos:
            red.append(Redaction(kind="participant_reaction", where="body", detail=r.content))
            continue
        body_reactions.append(r)

    timeline = [ev for ev in thread.timeline if ev.created_at < cutoff]
    n_late = len(thread.timeline) - len(timeline)
    if n_late:
        red.append(Redaction(kind="after_cutoff", where="timeline", detail=f"{n_late} events"))

    state, reason, closed_at, closed_by = state_at(thread, cutoff)
    labels, undated = labels_at(thread, cutoff)
    if undated:
        flags.append(f"labels without timeline events (dropped): {undated}")

    snap_thread = thread.model_copy(
        update={
            "body": body,
            "body_edits": [],
            "body_reactions": body_reactions,
            "comments": kept,
            "timeline": timeline,
            "final_state": state,
            "final_state_reason": reason,
            "final_labels": labels,
            "closed_at": closed_at,
            "closed_by": closed_by,
        }
    )
    return Snapshot(thread=snap_thread, cutoff=cutoff, participants=targets, redactions=red, flags=flags)


def collective_cutoff(thread: Thread, context_stage: str) -> datetime:
    if context_stage == "proposal_opening":
        return thread.created_at
    raise ValueError(f"Unsupported context stage: {context_stage}")


def collective_snapshot(thread: Thread, cutoff: datetime, *, opening: bool) -> Snapshot:
    """Restore the title and body without admitting events tied with opening."""
    title = thread.title
    for event in reversed(thread.timeline):
        if event.event == "renamed" and event.created_at >= cutoff:
            if not event.previous_title:
                raise ValueError(f"{thread.ref}: unavailable historical title")
            title = event.previous_title
    thread = thread.model_copy(update={"title": title})
    # An edit at the cutoff is after it, except that an opening's cutoff is the creation time itself.
    edited = thread.body_updated_at
    if edited and not thread.body_edits and edited != thread.created_at and edited >= cutoff:
        raise ValueError(f"{thread.ref}: opening post edited at {edited.isoformat()} with no public edit history")
    if opening:
        if thread.created_at != cutoff:
            raise ValueError("Opening snapshot requires the creation timestamp")
        body = thread.body
        if thread.body_edits:
            originals = [e for e in thread.body_edits if e.edited_at == cutoff]
            if len(originals) != 1 or originals[0].body is None:
                raise ValueError(f"{thread.ref}: cannot reconstruct original proposal text")
            body = originals[0].body
        shown = thread.model_copy(
            update={
                "body": body,
                "body_edits": [],
                "body_reactions": [],
                "comments": [],
                "timeline": [],
                "final_state": "open",
                "final_state_reason": None,
                "closed_at": None,
                "closed_by": None,
                "final_labels": [],
            }
        )
        return Snapshot(thread=shown, cutoff=cutoff)
    snap = build_snapshot(thread, cutoff, participant=None)
    if any("edit" in flag for flag in snap.flags):
        raise ValueError(f"{thread.ref}: unavailable historical text: {snap.flags}")
    return snap


def reaction_summary(reactions) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in reactions:
        out[r.content] = out.get(r.content, 0) + 1
    return out
