"""Select the pinned distribution image without logging image configuration."""

import json
import subprocess
import sys

EXPECTED = {
    "UPSTREAM": "scikit-learn/scikit-learn",
    "RFC_NUMBER": "16705",
    "COMMIT_SHA": "b853653234b6b0c15b2d2501db2e72041005f813",
}


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout


def classify(image):
    config = image.get("Config") or {}
    entrypoint = config.get("Entrypoint") or []
    if entrypoint not in (["/opt/forge/start.sh"], "/opt/forge/start.sh"):
        return "other"
    env = {}
    for item in config.get("Env") or []:
        key, _, value = item.partition("=")
        if key in EXPECTED:
            env[key] = value
    if env != EXPECTED:
        return "different snapshot"
    return "candidate"


def select(ref=None):
    try:
        ids = [ref] if ref else list(dict.fromkeys(docker("image", "ls", "--all", "--quiet", "--no-trunc").split()))
    except subprocess.CalledProcessError:
        raise SystemExit("Docker could not list local images. Check the active Docker context.") from None
    failures = other_snapshots = 0
    for name in ids:
        try:
            (data,) = json.loads(docker("image", "inspect", "--", name))
            status = classify(data)
            image_id = data["Id"]
            if not image_id.startswith("sha256:"):
                raise ValueError("Missing Docker image ID")
        except (subprocess.CalledProcessError, ValueError, TypeError, KeyError, AttributeError):
            failures += 1
            continue
        if status == "candidate":
            yield image_id
        other_snapshots += status == "different snapshot"
    print(
        f"Checked {len(ids)} local image IDs. Other forge snapshots: {other_snapshots}. Inspection failures: {failures}.",
        file=sys.stderr,
    )
    if failures:
        print("The inventory is incomplete. Some images could not be inspected.", file=sys.stderr)


if __name__ == "__main__":
    for candidate in select(*sys.argv[1:]):
        print(candidate)
