#!/bin/sh
# Runtime entrypoint: publish the read-only tokens on the shared volume
# (mounted read-only at /run/forge in the agent container), then start Gitea.
# /run/forge/token is the default identity's; /run/forge/tokens/<login> holds
# every identity's.
set -eu
mkdir -p /run/forge/tokens
cp /data/forge-token /run/forge/token
cp /data/forge-tokens/* /run/forge/tokens/
chmod 755 /run/forge/tokens
chmod 644 /run/forge/token /run/forge/tokens/*
exec /usr/bin/entrypoint "$@"
