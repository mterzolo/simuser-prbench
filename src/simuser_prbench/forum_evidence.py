"""Pinned, evaluator-only evidence from a public Python Discourse post."""

import hashlib
import json
import re
import tempfile
from pathlib import Path
from urllib.request import urlopen

POST = re.compile(r"https://discuss\.python\.org/t/([a-z0-9-]+)/([1-9][0-9]*)/([1-9][0-9]*)")


def read_post(url: str, digest: str, cache: Path, offline: bool):
    match = POST.fullmatch(url)
    if not match:
        raise ValueError(f"expected a discuss.python.org post permalink: {url}")
    slug, topic, number = match.groups()
    path = cache / "raw/discuss.python.org" / f"{topic}-{number}-{digest}.json"
    if path.exists():
        post = json.loads(path.read_text())
    else:
        if offline:
            raise ValueError(f"missing forum evidence; run comparison fetch: {url}")
        with urlopen(f"{url}.json?include_raw=true", timeout=60) as response:
            page = json.load(response)
        if page["slug"] != slug or page["id"] != int(topic):
            raise ValueError(f"topic mismatch: {url}")
        post = next((p for p in page["post_stream"]["posts"] if p["post_number"] == int(number)), None)
        if post is None:
            raise ValueError(f"missing decision post: {url}")
    if (
        post["topic_slug"] != slug
        or post["topic_id"] != int(topic)
        or post["post_number"] != int(number)
        or post["version"] != 1
    ):
        raise ValueError(f"expected the original, unedited post: {url}")
    if hashlib.sha256(post["raw"].encode()).hexdigest() != digest:
        raise ValueError(f"forum post digest mismatch: {url}")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
            json.dump(post, tmp)
        Path(tmp.name).replace(path)
    return {
        "url": url,
        "createdAt": post["created_at"],
        "lastEditedAt": post["updated_at"],
        "author": {"login": post["username"]},
        "body": post["raw"],
    }
