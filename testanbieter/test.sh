#!/bin/sh
# Prüft den Testanbieter mit Test-Telefonen in einem eigenen Docker-Netz (ohne ihn zu installieren), etwa 1 Minute.
# Images: IMAGE_PREFIX/IMAGE_ENDE wie in docker-compose.yml. BLEIBT=1 lässt alles stehen, ./test.sh --weg räumt auf
cd "$(dirname "$0")" || exit 1
export PROJEKT=testanbieter-test NETZWERK=container:testanbieter-test-netz
T=$(pwd)/.test
weg() { (cd "$T" 2>/dev/null && docker compose down -v >/dev/null 2>&1); docker rm -f testanbieter-test-netz >/dev/null 2>&1; docker network rm testanbieter-test >/dev/null 2>&1; rm -rf "$T"; }
[ "$1" = --weg ] && { weg; exit 0; }
weg
mkdir -p "$T/daten" && cp docker-compose.yml konfig.py "$T/" || exit 1
printf 'HOST_IP=172.31.250.2\nDOMAIN=anbieter.test\n' > "$T/.env"
docker network create --subnet 172.31.250.0/24 testanbieter-test >/dev/null || exit 1
docker run -d --name testanbieter-test-netz --network testanbieter-test --ip 172.31.250.2 python:3.12-slim sleep 3600 >/dev/null || exit 1
(cd "$T" && docker compose up -d 2>&1 | tail -1) || exit 1
docker run --rm -t --network testanbieter-test --ip 172.31.250.3 -v "$PWD/test.py:/t/test.py:ro" -v "$PWD/../tests/anlage/sipclient.py:/t/sipclient.py:ro" \
  -v "$T/daten/konten.json:/t/konten.json:ro" -e PYTHONDONTWRITEBYTECODE=1 python:3.12-slim python /t/test.py
rc=$?
(cd "$T" && docker compose logs --no-color > /tmp/testanbieter.log 2>&1)
if grep -E "kamailio.*(ERROR|CRITICAL)|asterisk.*(Error loading|could not be loaded)" /tmp/testanbieter.log | grep -v "tcp_read\|tls_" | head -5 | grep .; then rc=1; fi
echo "Protokoll: /tmp/testanbieter.log"
[ -n "$BLEIBT" ] || weg
exit $rc
