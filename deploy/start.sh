#!/bin/sh
set -eu
mkdir -p /app/artifacts/api
chown -R qa:qa /app/artifacts
exec runuser -u qa -- python -m backend.app.hosted
