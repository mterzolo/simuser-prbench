"""Build a repository wiki from the seed: one commit per known revision of
its page, authored by the revision's editor at its edit time, on `branch`:
Gitea serves a repository's wiki from the default branch it gave the
repository (the forge's `DEFAULT_BRANCH`). Runs inside the forge image at
build time. Standard library only.

    python3 build_wiki.py <seed/wiki> <repositories/<owner>/<name>.wiki.git> <branch>
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile


def main(seed: str, dest: str, branch: str) -> None:
    m = json.load(open(os.path.join(seed, "revisions.json")))
    work = tempfile.mkdtemp()
    subprocess.run(["git", "init", "-q", "-b", branch, work], check=True)
    for r in m["revisions"]:
        shutil.copy(os.path.join(seed, r["file"]), os.path.join(work, m["page"] + ".md"))
        who = r["editor"] or "wiki"
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": who,
            "GIT_AUTHOR_EMAIL": f"{who}@wiki.invalid",
            "GIT_AUTHOR_DATE": r["date"],
            "GIT_COMMITTER_NAME": who,
            "GIT_COMMITTER_EMAIL": f"{who}@wiki.invalid",
            "GIT_COMMITTER_DATE": r["date"],
        }
        subprocess.run(["git", "-C", work, "add", "-A"], check=True, env=env)
        msg = f"{m['page']}: edited by {who}"
        subprocess.run(["git", "-C", work, "commit", "-q", "--allow-empty", "-m", msg], check=True, env=env)
    subprocess.run(["git", "clone", "-q", "--bare", work, dest], check=True)
    shutil.rmtree(work)
    print(json.dumps({"wiki": dest, "page": m["page"], "revisions": len(m["revisions"])}))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
