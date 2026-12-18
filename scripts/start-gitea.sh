#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
pid=
cleanup() {
    if [ -n "$pid" ]; then
        kill -TERM "$pid" 2>/dev/null || :
        wait "$pid" 2>/dev/null || :
    fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
if curl -q --noproxy '*' -fs --max-time 3 http://127.0.0.1:3000/api/healthz >/dev/null; then
    echo 'Checking running local Gitea against the expected commit and issue.'
else
    log=$(mktemp "${TMPDIR:-/tmp}/prbench-gitea.XXXXXXXX")
    sh scripts/viewer.sh "$@" > "$log" 2>&1 &
    pid=$!
    echo "Starting the local forge. Log: $log"
    while kill -0 "$pid" 2>/dev/null && ! grep -q '^Gitea: ' "$log"; do sleep 1; done
    cat "$log"
    if ! grep -q '^Gitea: ' "$log" || ! kill -0 "$pid" 2>/dev/null; then
        echo 'No Gitea. Stopping before any simulated votes.' >&2
        exit 1
    fi
fi
python3 -IBS scripts/replay.py --gitea --serve --port 8789
