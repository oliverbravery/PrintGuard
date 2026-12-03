#!/usr/bin/env bash
# Captures what a released hub saves, for tests/test_saved_states.py. Runs that release's image
# on an empty volume, seeds it through web/launch/upgrade.spec.ts, stops it and copies out
# state.json and prints/. Needs Docker and `npm ci` in web/. Usage: capture.sh 3.0.1
set -euo pipefail

RELEASE="${1:?usage: capture.sh <version>}"
PORT=8010
HERE="$(cd "$(dirname "$0")" && pwd)"
CONTAINER="printguard-capture-${RELEASE}"
SEEDED="$(mktemp)"
trap 'rm -f "$SEEDED"; docker rm -fv "$CONTAINER" > /dev/null 2>&1 || true' EXIT

docker rm -fv "$CONTAINER" > /dev/null 2>&1 || true
docker run -d --name "$CONTAINER" -p "${PORT}:8000" --add-host host.docker.internal:host-gateway \
  "ghcr.io/oliverbravery/printguard:${RELEASE}"
(cd "$HERE/../../web" && PRINTGUARD_URL="http://localhost:${PORT}" PRINTGUARD_CAMERA_HOST=host.docker.internal \
  PRINTGUARD_SEEDED="$SEEDED" npx playwright test --project=upgrade --grep seeds)
docker stop "$CONTAINER"
rm -rf "${HERE:?}/${RELEASE}" && mkdir -p "$HERE/$RELEASE"
docker cp "$CONTAINER:/data/state.json" "$HERE/$RELEASE/"
docker cp "$CONTAINER:/data/prints" "$HERE/$RELEASE/" 2> /dev/null || true
rmdir "$HERE/$RELEASE/prints" 2> /dev/null || true
