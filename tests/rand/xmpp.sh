#!/bin/sh
# Probelauf XMPP am Rand-Proxy: Dienst xmpp (Image telrise-kamailio) zwischen echtem telrise und einem fremden Prosody.
#   tests/rand/xmpp.sh          BLEIBT=1 lässt alles stehen
cd "$(dirname "$0")/../.." || exit 1
N=xmpptest
weg() { docker rm -f $N-rand $N-fremd $N-zentrale >/dev/null 2>&1; docker network rm $N >/dev/null 2>&1; }
weg
T=$(mktemp -d "${TMPDIR:-/tmp}/xmpptest.XXXXXX"); chmod 755 "$T"; mkdir -p "$T/wg/rand/tls" "$T/austausch"
docker build -q -t telrise-tests -f tests/Dockerfile . >/dev/null && docker build -q -t $N-kamailio kamailio >/dev/null || exit 1
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$T/wg/rand/tls/key.pem" -out "$T/wg/rand/tls/cert.pem" -days 3 \
  -subj /CN=sip-gw.a.example.net -addext subjectAltName=DNS:sip-gw.a.example.net 2>/dev/null
echo '{"an": true, "domains": ["a.example.net"]}' > "$T/wg/rand/xmpp.json"
echo '{"token": "probelauf-token-0123456789abcdef", "zentrale_wg_ip": "172.28.77.10"}' > "$T/wg/standort.json"
docker network create --subnet 172.28.77.0/24 $N >/dev/null || exit 1
docker run -d --name $N-fremd --network $N --ip 172.28.77.12 --network-alias b.example.net -v "$T/austausch:/austausch" \
  -v "$PWD/tests/rand/xmpp:/t:ro" --entrypoint python3 $N-kamailio /t/fremd.py >/dev/null
docker run -d --name $N-rand --network $N --ip 172.28.77.11 --network-alias a.example.net --init --security-opt no-new-privileges:true \
  --cap-drop ALL --cap-add SETUID --cap-add SETGID --cap-add CHOWN --cap-add KILL -v "$T/wg:/data/wg:ro" \
  --entrypoint python3 $N-kamailio /usr/local/bin/rand_xmpp.py >/dev/null
docker run --name $N-zentrale --network $N --ip 172.28.77.10 -v "$PWD:/app:ro" -v "$T/austausch:/austausch" \
  -e PYTHONDONTWRITEBYTECODE=1 telrise-tests python /app/tests/rand/xmpp/zentrale.py; rc=$?
docker logs $N-rand > "${TMPDIR:-/tmp}/xmpptest-rand.log" 2>&1
grep -q "Hallo draußen\|Antwort von" "${TMPDIR:-/tmp}/xmpptest-rand.log" && { echo "FEHLER  Text im Protokoll des Rands"; rc=1; }
[ -n "$BLEIBT" ] || { weg; rm -rf "$T"; }
exit $rc
