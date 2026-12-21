#!/bin/sh
# Paketversionen erneuern: schreibt requirements.lock (telrise) und push-relay/requirements.lock mit festen Versionen und
# SHA-256 aus den requirements.txt. Von selbst ändert sich keine Version mehr, also ab und zu laufen lassen (Sicherheits-
# updates), danach tests/run.sh. Braucht Docker und Internet.
set -e
cd "$(dirname "$0")/.."
docker run --rm -v "$PWD:/r" python:3.12-slim sh -ec '
pip install -q uv
for d in . push-relay; do
    cd "/r/$d"
    uv pip compile -q --universal --python-version 3.12 --generate-hashes --upgrade --no-header requirements.txt -o requirements.lock
done'
