import hashlib
import io
import json

import pytest

from simuser_prbench import forum_evidence


def test_pinned_discourse_evidence(tmp_path, monkeypatch):
    url = "https://discuss.python.org/t/typing/123/4"
    raw = "Réponse."
    digest = hashlib.sha256(raw.encode()).hexdigest()
    post = {
        "topic_id": 123,
        "topic_slug": "typing",
        "post_number": 4,
        "version": 1,
        "raw": raw,
        "username": "member",
        "created_at": "2023-01-02T00:00:00Z",
        "updated_at": "2023-01-02T00:00:00Z",
    }
    page = {"slug": "typing", "id": 123, "post_stream": {"posts": [post]}}

    def retrieve(endpoint, timeout):
        assert endpoint == f"{url}.json?include_raw=true"
        return io.BytesIO(json.dumps(page).encode())

    monkeypatch.setattr(forum_evidence, "urlopen", retrieve)
    read = forum_evidence.read_post
    with pytest.raises(ValueError, match="missing forum evidence"):
        read(url, digest, tmp_path, True)
    with pytest.raises(ValueError, match="digest mismatch"):
        read(url, "0" * 64, tmp_path, False)
    row = read(url, digest, tmp_path, False)
    assert row["author"]["login"] == "member" and row["body"] == raw
    assert read(url, digest, tmp_path, True) == row
    with pytest.raises(ValueError):
        read(url.replace("/typing/", "/other/"), digest, tmp_path, True)
    post["version"] = 2
    with pytest.raises(ValueError, match="unedited"):
        read(url, digest, tmp_path / "another", False)
