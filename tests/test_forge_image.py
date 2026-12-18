"""Docker image discovery regressions, independent of the host engine."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

script = Path(__file__).resolve().parents[1] / "scripts/forge_image.py"
spec = importlib.util.spec_from_file_location("forge_image", script)
images = importlib.util.module_from_spec(spec)
spec.loader.exec_module(images)


@pytest.mark.parametrize(
    "config", [None, {}, {"Entrypoint": None}, {"Entrypoint": ["/opt/forge/start.sh"]}, {"Env": None}]
)
def test_optional_docker_fields(config):
    assert images.classify({"Config": config}) != "candidate"


def test_scan_skips_unrelated_and_failed_images(monkeypatch, capsys):
    def docker(*args):
        if args[1] == "ls":
            return "missing\nold\nerror\nmatch\nmatch\n"
        assert args[:3] == ("image", "inspect", "--")
        ref = args[-1]
        if ref == "error":
            raise subprocess.CalledProcessError(1, ["docker"])
        values = dict(images.EXPECTED)
        if ref == "old":
            values["COMMIT_SHA"] = "other"
        config = {"Env": [f"{k}={v}" for k, v in values.items()] + ["UNRELATED=redacted"]}
        if ref != "missing":
            config["Entrypoint"] = ["/opt/forge/start.sh"]
        return json.dumps([{"Id": "sha256:" + ref, "Config": config}])

    monkeypatch.setattr(images, "docker", docker)
    assert list(images.select()) == ["sha256:match"]
    log = capsys.readouterr().err
    assert "redacted" not in log and "Inspection failures: 1" in log and "Other forge snapshots: 1" in log


def test_empty_inventory(monkeypatch, capsys):
    monkeypatch.setattr(images, "docker", lambda *args: "")
    assert not list(images.select())
    assert "Checked 0" in capsys.readouterr().err


def test_inventory_failure(monkeypatch):
    def fail(*args):
        raise subprocess.CalledProcessError(1, ["docker"])

    monkeypatch.setattr(images, "docker", fail)
    with pytest.raises(SystemExit, match="could not list"):
        list(images.select())
