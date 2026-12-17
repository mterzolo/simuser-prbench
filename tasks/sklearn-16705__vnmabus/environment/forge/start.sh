#!/bin/sh
# Runtime entrypoint: publish the participant's token on the shared volume
# (mounted read-only at /run/forge in the agent container), then start Gitea.
set -eu
mkdir -p /run/forge
cp /data/forge-token /run/forge/token
chmod 644 /run/forge/token
exec /usr/bin/entrypoint "$@"
