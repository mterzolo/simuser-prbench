from datetime import UTC, datetime, timedelta

import pytest

from simuser_prbench.models import Comment, Edit, Reaction, Thread, TimelineEvent

T0 = datetime(2024, 1, 1, tzinfo=UTC)


def at(days: float) -> datetime:
    return T0 + timedelta(days=days)


@pytest.fixture
def thread() -> Thread:
    """A small RFC thread with every leakage path the snapshot must handle.

    Timeline (days from T0):
      0  opened by alice, labeled "RFC"
      1  bob comments (later edited on day 9, with history)
      2  carol (the participant) argues against
      3  dave quotes carol and @-mentions her
      4  erin comments, unrelated
      5  CUTOFF for carol's later decision
      5  carol closes with a comment
      6  frank comments after the close
    """
    return Thread(
        source="github",
        repo="org/proj",
        number=7,
        kind="issue",
        url="https://github.com/org/proj/issues/7",
        title="RFC: add widgets",
        author="alice",
        created_at=at(0),
        body="We should add widgets to the core library.",
        body_reactions=[
            Reaction(user="bob", content="+1", created_at=at(1)),
            Reaction(user="carol", content="-1", created_at=at(2)),
            Reaction(user="zed", content="+1", created_at=at(8)),
        ],
        comments=[
            Comment(
                id=1,
                author="bob",
                association="MEMBER",
                created_at=at(1),
                updated_at=at(9),
                body="Widgets are great and we have wanted them since forever. EDIT: after the vote, I changed my mind.",
                edits=[
                    Edit(edited_at=at(1), body="Widgets are great and we have wanted them since forever."),
                    Edit(
                        edited_at=at(9),
                        body="Widgets are great and we have wanted them since forever. EDIT: after the vote, I changed my mind.",
                    ),
                ],
                reactions=[Reaction(user="carol", content="confused", created_at=at(1.5))],
            ),
            Comment(
                id=2,
                author="carol",
                association="MEMBER",
                created_at=at(2),
                updated_at=at(2),
                body="I am against this because widgets would double our maintenance burden for very little gain.",
            ),
            Comment(
                id=3,
                author="dave",
                created_at=at(3),
                updated_at=at(3),
                body="> widgets would double our maintenance burden for very little gain\n\n@carol I disagree, the burden is small.",
            ),
            Comment(
                id=4,
                author="erin",
                created_at=at(4),
                updated_at=at(4),
                body="> We should add widgets\n\nAgreed with the proposal.",
                reactions=[
                    Reaction(user="bob", content="+1", created_at=at(4.5)),
                    Reaction(user="frank", content="+1", created_at=at(7)),
                ],
            ),
            Comment(
                id=5,
                author="carol",
                association="MEMBER",
                created_at=at(5),
                updated_at=at(5),
                body="Closing: we will not add widgets.",
            ),
            Comment(id=6, author="frank", created_at=at(6), updated_at=at(6), body="Sad to see this closed."),
        ],
        timeline=[
            TimelineEvent(event="labeled", actor="alice", created_at=at(0), label="RFC"),
            TimelineEvent(event="labeled", actor="carol", created_at=at(5), label="wontfix"),
            TimelineEvent(event="closed", actor="carol", created_at=at(5), state_reason="not_planned"),
        ],
        final_state="closed",
        final_state_reason="not_planned",
        final_labels=["RFC", "wontfix"],
        closed_at=at(5),
        closed_by="carol",
    )
