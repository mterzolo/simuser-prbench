from datetime import UTC, datetime

import pytest

from simuser_prbench.github import GitHub

CUTOFF = datetime(2018, 12, 18, 6, 15, tzinfo=UTC)


def push(time, head, committed="06:02"):
    prior = {"oid": head, "committedDate": f"2018-12-18T{committed}:00Z"} if head else None
    return {"createdAt": f"2018-12-18T{time}:00Z", "beforeCommit": prior}


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ([push("05:54", "old"), push("07:37", "target")], True),
        ([push("06:15", "target")], False),
        ([push("07:37", "other"), push("07:38", "target")], False),
        ([push("07:37", "target", "06:16")], False),
        ([push("07:37", None)], False),
        ([], False),
    ],
)
def test_displaced_head(tmp_path, monkeypatch, events, expected):
    gh = GitHub(tmp_path, offline=True)

    def graphql(query, **variables):
        assert variables == {"owner": "org", "name": "project", "number": 42}
        return {"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": events}}}}}

    monkeypatch.setattr(gh, "graphql", graphql)
    assert gh._displaced_head("org/project", 42, "target", CUTOFF) is expected
