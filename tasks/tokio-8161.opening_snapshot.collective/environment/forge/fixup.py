"""Post-restore fixups on the Gitea SQLite DB. Runs inside the forge image at
build time, with Gitea stopped. Standard library only.

1. Link migrated content to local accounts. `restore-repo` stores authors as
   `original_author` placeholders; poster_id / user_id are pointed at the real
   local user so "my issues", "my comments" and reaction authorship work.
2. Restore reaction timestamps, which Gitea's migration format does not carry.
"""

import json
import sqlite3
import sys
from datetime import datetime


def unix(ts: str) -> int:
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())


def main(db_path: str, manifest_path: str) -> None:
    m = json.load(open(manifest_path))
    db = sqlite3.connect(db_path)
    cur = db.cursor()
    users = {name.lower(): uid for uid, name in cur.execute("SELECT id, lower_name FROM user")}

    # ---- 1. authorship
    linked = {"issue": 0, "comment": 0, "reaction": 0}
    for table, col in (("issue", "poster_id"), ("comment", "poster_id"), ("reaction", "user_id")):
        rows = cur.execute(f"SELECT id, original_author FROM {table} WHERE original_author != ''").fetchall()
        for rid, author in rows:
            uid = users.get(author.lower())
            if uid is None:
                continue
            cur.execute(
                f"UPDATE {table} SET {col} = ?, original_author = '', original_author_id = 0 WHERE id = ?",
                (uid, rid),
            )
            linked[table] += 1

    # ---- 2. reaction timestamps
    repo_id = cur.execute(
        "SELECT r.id FROM repository r JOIN user u ON u.id = r.owner_id WHERE u.lower_name = ? AND r.lower_name = ?",
        (m["owner"].lower(), m["repo"].lower()),
    ).fetchone()[0]
    issue_ids = {idx: iid for iid, idx in cur.execute("SELECT id, \"index\" FROM issue WHERE repo_id = ?", (repo_id,))}
    fixed_rx, missing_rx = 0, 0
    unmatched = []
    for r in m["reactions"]:
        issue_id = issue_ids.get(r["issue"])
        uid = users.get(r["user"].lower())
        if issue_id is None or uid is None:
            missing_rx += 1
            unmatched.append({**r, "why": "no issue" if issue_id is None else "no user"})
            continue
        # A PR review and its inline comments share author and timestamp, so
        # (poster, time) can match several comments; the reaction row decides.
        comment_ids = [0]
        if r["comment_created"]:
            comment_ids = [
                cid
                for (cid,) in cur.execute(
                    "SELECT c.id FROM comment c JOIN user u ON u.id = c.poster_id "
                    "WHERE c.issue_id = ? AND c.created_unix = ? AND u.lower_name = ?",
                    (issue_id, unix(r["comment_created"]), r["comment_poster"].lower()),
                )
            ]
            if not comment_ids:
                missing_rx += 1
                unmatched.append({**r, "why": "no comment"})
                continue
        marks = ",".join("?" * len(comment_ids))
        n = cur.execute(
            f"UPDATE reaction SET created_unix = ? WHERE issue_id = ? AND comment_id IN ({marks}) "
            "AND user_id = ? AND type = ?",
            (unix(r["created"]), issue_id, *comment_ids, uid, r["content"]),
        ).rowcount
        fixed_rx += n
        if not n:
            missing_rx += 1
            unmatched.append({**r, "why": "no reaction row"})

    db.commit()
    print(json.dumps({"linked": linked, "reaction_timestamps": fixed_rx, "reactions_unmatched": missing_rx}))
    for u in unmatched:
        print("unmatched:", json.dumps(u))
    if missing_rx:
        sys.exit(f"fixup: {missing_rx} reactions could not be matched")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
