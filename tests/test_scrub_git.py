"""The in-image history rewrite, run on a real shallow clone."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from simuser_prbench.scrubtext import TextScrubber

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "simuser_prbench"


def git(cwd, *args):
    env = {"GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z", "HOME": str(cwd)}
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True, env=env).stdout


@pytest.fixture
def shallow(tmp_path):
    up = tmp_path / "up"
    up.mkdir()
    git(up, "init", "-q", "-b", "main")
    git(up, "config", "user.name", "Real Person")
    git(up, "config", "user.email", "real@example.com")
    shas = []
    for i, msg in enumerate(["Initial", "Add typing (#16705)", "Thanks @NicolasHug, see #22722", "Tweak"]):
        (up / "f.txt").write_text(str(i))
        git(up, "add", "f.txt")
        git(up, "commit", "-q", "-m", msg if i != 3 else f"Revert {shas[-1][:9]}")
        shas.append(git(up, "rev-parse", "HEAD").strip())
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--depth", "3", f"file://{up}", str(clone)], check=True)
    return clone, shas


def _scrub(tmp_path, repo_dir):
    s = TextScrubber("rfc-1", "org/proj")
    s.add_handles({"NicolasHug"})
    s.add_numbers({16705})
    build = tmp_path / "scrub-build"  # laid out as taskgen writes it
    build.mkdir(exist_ok=True)
    shutil.copy(PKG / "scrubtext.py", build)
    shutil.copy(PKG / "templates" / "scrub" / "scrub_git.py", build)
    cfg = build / "config.json"
    cfg.write_text(json.dumps(s.to_json()))
    out = subprocess.run(
        [sys.executable, str(build / "scrub_git.py"), str(cfg), str(repo_dir), "main"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    return s


def test_rewrite_changes_every_sha_and_scrubs_messages(tmp_path, shallow):
    clone, shas = shallow
    tree = git(clone, "rev-parse", "HEAD^{tree}")
    s = _scrub(tmp_path, clone)
    log = git(clone, "log", "--format=%H %an %s")
    assert not any(sha in log for sha in shas)
    assert "NicolasHug" not in log and "#16705" not in log and "#22722" not in log
    assert f"#{s.numbers[16705]}" in log and "Real Person" in log  # authors are kept
    assert git(clone, "rev-parse", "HEAD^{tree}") == tree  # code unchanged
    assert len(log.splitlines()) == 3 and not (clone / ".git" / "shallow").exists()
    revert = git(clone, "log", "-1", "--format=%s")
    parent = git(clone, "rev-parse", "HEAD~1").strip()
    assert revert == f"Revert {parent[:9]}\n"  # SHAs of earlier commits point at their rewritten selves
    for sha in shas[1:]:
        assert subprocess.run(["git", "-C", str(clone), "cat-file", "-e", sha], check=False).returncode != 0  # pruned
    assert git(clone, "status", "--porcelain") == ""


def test_rewrite_is_deterministic_for_bare_and_worktree(tmp_path, shallow):
    clone, _ = shallow
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "-q", "--bare", "--depth", "3", f"file://{tmp_path / 'up'}", str(bare)], check=True)
    _scrub(tmp_path, clone)
    _scrub(tmp_path, bare)
    assert git(clone, "rev-parse", "HEAD") == git(bare, "rev-parse", "main")
