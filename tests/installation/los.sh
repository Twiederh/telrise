#!/bin/sh
# Ende-zu-Ende-Test der Installation (installation/install.sh, Dienste-Agent): Images aus dem Repo bauen, in eine
# eigene Registry schieben, install.sh in einem leeren Debian-12-„Server“ mit eigenem dockerd (privilegiert) laufen
# lassen und die Abläufe I1–I17 fahren (tests/installation/ablaeufe.py, von außen tests/installation/pruefer.py).
# Braucht Docker, kein GitHub; aus dem Internet nur die festen Images von Traefik und Pebble (Docker Hub, ghcr.io).
#   tests/installation/los.sh            alles, danach wegräumen
#   BLEIBT=1 tests/installation/los.sh   danach stehen lassen (wegräumen: tests/installation/los.sh --weg)
#   tests/installation/los.sh I17        nur I1–I7, I10 (Zertifikat) und I17 (Rand-Proxy), zum Nacharbeiten
# Alles heißt telriseinst-*: Container telriseinst-registry, telriseinst-server, Netz telriseinst-netz, Volumes telriseinst-*.
# Versionen: „alt“, „neu“ (telrise mit Label telriseinst.version=neu) und „kaputt“ (telrise ändert Daten, endet mit
# Exit 1 und hat kein tar, tests/installation/kaputt/), als
# Image-Tags je ein fester 40-stelliger SHA. Protokolle: $LOGS (Standard /tmp/telriseinst).
# Festes Netz 172.28.250.0/24 (Registry .2, Server .3, Pebble .4, pebble-challtestsrv .5, zentraler Push-Dienst .6,
# APNs-Attrappe .7, Prüfer .9): Gibt es auf dem
# Rechner schon ein Docker-Netz oder eine Route in diesem Bereich, scheitert `docker network create` – dann NETZ unten
# ändern. Zertifikate (I10) stellt Pebble aus (Test-CA, tests/installation/pebble/); challtestsrv löst jeden Namen,
# also auch $NAME, auf den Server auf. Der Prüfer liegt im äußeren Netz und gilt für die Anlage als öffentlich.
# I13: zentraler Push-Dienst (telriseinst-zentrale, Image des Relays mit RELAY_ROLLE=zentral, Test-.p8 im Volume
# telriseinst-zentrale) schickt an die APNs-Attrappe (telriseinst-apns, tests/installation/apns_attrappe.py) statt an Apple.
# I15: zweiter „leerer Server“ telriseinst-standort (.10, dazu .2 im LAN des Standorts telriseinst-lan 172.28.251.0/24,
# Standardroute dorthin) koppelt sich per install.sh --standort (tests/installation/standort.py); das Test-Telefon
# telriseinst-telefon (.11, im LAN .20) ruft über Zentrale und Proxy (tests/installation/telefone.py, Telefone aus
# tests/anlage/sipclient.py). TUNNELAUS/TUNNELAN von telefone.py setzt los.sh als nft-Tabelle im Standort-Server.
# I16: dritter „leerer Server“ telriseinst-standort2 (.12, dazu .2 im LAN telriseinst-lan2 172.28.252.0/24, Standardroute
# dorthin) koppelt sich per install.sh --standort … --zentrale-verbindet (tests/installation/standort_verbindet.py):
# Die Zentrale baut den Tunnel zu .12:51820 auf; neue Verbindungen von dort zur Zentrale (.3) verwirft die
# iptables-Kette TELRISEINST-SPERRE (Antworten erlaubt). Das Telefon telriseinst-telefon hängt dafür auch im LAN2 (.20).
# I17: vierter „leerer Server“ telriseinst-rand (.14, nur im äußeren Netz = öffentlich) koppelt sich per install.sh --rand …
# --zentrale-verbindet (tests/installation/rand.py), Sperre wie I16; das simulierte Amt telriseinst-amt (.15,
# tests/anlage/amt aus dem Asterisk-Image, Kennwort per --env-file) ist der Anbieter der Leitung am Rand. Die App
# draußen ist telriseinst-telefon (.11); TUNNELAUS/TUNNELAN setzt los.sh in telrise-rand-wg (Notbetrieb).
cd "$(dirname "$0")/../.." || exit 1
LOGS=${LOGS:-/tmp/telriseinst}
NETZ=172.28.250
REGISTRY=$NETZ.2:5000          # so sehen Server und Anlage die Registry
SERVER=$NETZ.3
PEBBLE_IP=$NETZ.4
DNS_IP=$NETZ.5
ZENTRALE_IP=$NETZ.6
APNS_IP=$NETZ.7
PRUEFER_IP=$NETZ.9
STANDORT_IP=$NETZ.10
TELEFON_IP=$NETZ.11
STANDORT2_IP=$NETZ.12          # I16, ablaeufe.STANDORT2_ADRESSE
RAND_IP=$NETZ.14               # I17, ablaeufe.RAND_ADRESSE
AMT_IP=$NETZ.15                # I17, ablaeufe.AMT_ADRESSE
LAN=172.28.251                 # LAN des Standorts (I15): Gateway .1, Standort-Server .2, Telefon .20
LAN2=172.28.252                # LAN des Standorts „Zentrale verbindet“ (I16), Aufbau wie LAN
NAME=anlage.test
TRAEFIK=traefik:v3.7.23                      # wie in installation/docker-compose.yml
PEBBLE_BILD=ghcr.io/letsencrypt/pebble:2.7.0
DNS_BILD=ghcr.io/letsencrypt/pebble-challtestsrv:2.7.0
sha() { printf 'telriseinst-%s' "$1" | git hash-object --stdin; }
ALT=$(sha alt); NEU=$(sha neu); KAPUTT=$(sha kaputt)
# Bild im Repo : Name in der Registry
BILDER="web:telrise voicemail:telrise-voicemail kamailio:telrise-kamailio rtpengine:telrise-rtpengine relay:telrise-push-relay recorder:telrise-recorder"

# Standard-Aufräumen behält die gebauten telriseinst-*-Images als Cache für den nächsten Lauf, --weg entfernt auch sie.
weg() {
    docker rm -f telriseinst-server telriseinst-registry telriseinst-pruefer telriseinst-pebble telriseinst-challtestsrv \
        telriseinst-zentrale telriseinst-apns telriseinst-standort telriseinst-standort2 telriseinst-telefon telriseinst-rand \
        telriseinst-amt >/dev/null 2>&1
    docker network rm telriseinst-netz telriseinst-lan telriseinst-lan2 >/dev/null 2>&1
    docker volume rm telriseinst-server-docker telriseinst-registry-daten telriseinst-pebble telriseinst-zentrale \
        telriseinst-standort-docker telriseinst-standort2-docker telriseinst-rand-docker >/dev/null 2>&1
    docker rmi telriseinst-neu:web telriseinst-kaputt:web >/dev/null 2>&1
    return 0
}
if [ "${1:-}" = --weg ]; then
    weg
    docker rmi telriseinst-web telriseinst-voicemail telriseinst-kamailio telriseinst-rtpengine telriseinst-relay telriseinst-recorder \
        telriseinst-server >/dev/null 2>&1
    exit 0
fi
NUR17=
[ "${1:-}" = I17 ] && NUR17=1
weg
[ "${BLEIBT:-}" ] || trap weg EXIT
trap 'exit 130' INT TERM
mkdir -p "$LOGS"
beginn=$(date +%s)

echo "Images bauen …"
bauen() {   # bauen <name> <ordner>
    docker build -t "telriseinst-$1" "$2" >"$LOGS/bauen-$1.log" 2>&1 || { tail -30 "$LOGS/bauen-$1.log"; exit 1; }
}
bauen web . ; bauen voicemail ./asterisk ; bauen kamailio ./kamailio ; bauen rtpengine ./rtpengine
bauen relay ./push-relay ; bauen recorder ./recorder ; bauen server tests/installation
printf 'FROM telriseinst-web\nLABEL telriseinst.version=neu\n' | docker build -q -t telriseinst-neu:web - >/dev/null || exit 1
docker build -q -t telriseinst-kaputt:web tests/installation/kaputt >/dev/null || exit 1
for b in "$TRAEFIK" "$PEBBLE_BILD" "$DNS_BILD"; do
    docker image inspect "$b" >/dev/null 2>&1 || docker pull -q "$b" >/dev/null || { echo "$b lässt sich nicht laden"; exit 1; }
done

echo "Registry und Server …"
docker network create --subnet "$NETZ.0/24" telriseinst-netz >/dev/null || exit 1
docker run -d --name telriseinst-registry --network telriseinst-netz --ip "$NETZ.2" \
    -v telriseinst-registry-daten:/var/lib/registry registry:2.8.3 >/dev/null || exit 1
# Pebble: eigene Test-CA für die ACME-Schnittstelle (lego prüft sie), DNS über challtestsrv, HTTP-01 an Port 80
docker run --rm -v telriseinst-pebble:/zert -v "$PWD/tests/installation/pebble:/q:ro" --entrypoint sh telriseinst-server \
    /q/zertifikat.sh /zert "$PEBBLE_IP" || { echo "Test-CA für Pebble gescheitert"; exit 1; }
docker run -d --name telriseinst-challtestsrv --network telriseinst-netz --ip "$DNS_IP" "$DNS_BILD" \
    -defaultIPv4 "$SERVER" -defaultIPv6 "" -http01 "" -https01 "" -tlsalpn01 "" -doh "" >/dev/null || exit 1
docker run -d --name telriseinst-pebble --network telriseinst-netz --ip "$PEBBLE_IP" \
    -e PEBBLE_VA_NOSLEEP=1 -e PEBBLE_VA_ALWAYS_VALID=0 -e PEBBLE_WFE_NONCEREJECT=0 \
    -v telriseinst-pebble:/zert:ro -v "$PWD/tests/installation/pebble/pebble.json:/pebble.json:ro" \
    "$PEBBLE_BILD" -config /pebble.json -dnsserver "$DNS_IP:8053" >/dev/null || exit 1
# Zentraler Push-Dienst (I13) mit Test-APNs-Schlüssel (EC P-256, hier erzeugt) und der Attrappe statt Apple;
# RELAY_PROXY_NETZE leer: kein X-Forwarded-For, die Ports prüft er an der Adresse der Verbindung (Server)
docker run --rm -v telriseinst-zentrale:/data --entrypoint python3 telriseinst-relay -c '
import os
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
os.makedirs("/data/apns", exist_ok=True)
pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
fd = os.open("/data/apns/AuthKey.p8", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, pem)
os.close(fd)' || { echo "Test-Schlüssel für die Zentrale gescheitert"; exit 1; }
docker run -d --name telriseinst-apns --network telriseinst-netz --ip "$APNS_IP" -v "$PWD/tests/installation:/test:ro" \
    --entrypoint python3 telriseinst-relay -u /test/apns_attrappe.py >/dev/null || exit 1
docker run -d --name telriseinst-zentrale --network telriseinst-netz --ip "$ZENTRALE_IP" -v telriseinst-zentrale:/data \
    -e RELAY_ROLLE=zentral -e RELAY_HTTP_HOST=0.0.0.0 -e RELAY_HTTP_PORT=8093 -e RELAY_DATA_DIR=/data \
    -e APNS_TEAM_ID=TESTTEAM01 -e APNS_KEY_ID=TESTKEY001 -e APNS_KEY_PATH=/data/apns/AuthKey.p8 \
    -e APNS_URL="http://$APNS_IP:8443" -e RELAY_PROXY_NETZE= telriseinst-relay >/dev/null || exit 1
docker run -d --privileged --init --name telriseinst-server --hostname telriseinst-server --network telriseinst-netz --ip "$SERVER" \
    -e DOCKER_REGISTRY="$REGISTRY" -v telriseinst-server-docker:/var/lib/docker -v telriseinst-pebble:/pebble:ro \
    -v "$PWD/installation:/installation:ro" -v "$PWD/tests/installation:/test:ro" -v "$PWD/tests/anlage:/anlage:ro" \
    telriseinst-server >/dev/null || exit 1
i=0
until docker exec telriseinst-server docker info >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 60 ] || { echo "dockerd im Server startet nicht"; docker exec telriseinst-server tail -20 /var/log/dockerd.log; exit 1; }
    sleep 1
done

# Docker Desktop erreicht einen veröffentlichten Port der Registry nicht (Daemon in der VM, 127.0.0.1 ist dort
# nicht der Mac). Deshalb: Images in den Server laden, dort mit den Tags der Versionen in die Registry schieben
# und wieder löschen, damit install.sh und der Agent wirklich aus der Registry laden.
echo "Images in die Registry …"
docker save telriseinst-web telriseinst-voicemail telriseinst-kamailio telriseinst-rtpengine telriseinst-relay telriseinst-recorder \
    telriseinst-neu:web telriseinst-kaputt:web "$TRAEFIK" | docker exec -i telriseinst-server docker load >"$LOGS/push.log" 2>&1 \
    || { echo "Images lassen sich nicht in den Server laden"; tail -5 "$LOGS/push.log"; exit 1; }
docker exec -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" -e ZIEL="$REGISTRY/example" -e BILDER="$BILDER" \
    -e TRAEFIK="$TRAEFIK" -e REGISTRY="$REGISTRY" telriseinst-server sh -c '
    set -e
    # Traefik aus der Registry (Server ohne Docker Hub): install.sh bekommt TRAEFIK_IMAGE
    docker tag "$TRAEFIK" "$REGISTRY/$TRAEFIK"
    docker push -q "$REGISTRY/$TRAEFIK"
    docker rmi -f "$REGISTRY/$TRAEFIK" "$TRAEFIK" >/dev/null
    for b in $BILDER; do
        quelle=telriseinst-${b%%:*} name=${b#*:}
        for v in alt neu kaputt; do
            bild=$quelle
            [ "$name" = telrise ] && [ "$v" != alt ] && bild=telriseinst-$v:web
            case $v in alt) tag=$ALT ;; neu) tag=$NEU ;; kaputt) tag=$KAPUTT ;; esac
            docker tag "$bild" "$ZIEL/$name:$tag"
            docker push -q "$ZIEL/$name:$tag"
            docker rmi -f "$ZIEL/$name:$tag" >/dev/null
        done
    done
    docker image prune -af >/dev/null
    [ -z "$(docker images -q)" ]' >>"$LOGS/push.log" 2>&1 \
    || { echo "Push in die Registry gescheitert"; tail -5 "$LOGS/push.log"; exit 1; }
echo "vorbereitet nach $(($(date +%s) - beginn)) s"

ablaeufe() {    # stdin geht an ablaeufe.py (I13: Schlüssel der Zentrale)
    docker exec -i -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" -e REGISTRY="$REGISTRY" -e NAME="$NAME" \
        -e TRAEFIK_BILD="$REGISTRY/$TRAEFIK" -e PEBBLE="https://$PEBBLE_IP:14000/dir" \
        -e ZENTRALE="http://$ZENTRALE_IP:8093" -e APNS_ATTRAPPE="http://$APNS_IP:8443" telriseinst-server \
        python3 -u /test/ablaeufe.py "$@"
}
# Prüfer: anderer Rechner im äußeren Netz (öffentliche Adresse für die Anlage)
pruefer() {     # pruefer <entrypoint> <argumente …>
    e=$1; shift
    docker run --rm -i --name telriseinst-pruefer --network telriseinst-netz --ip "$PRUEFER_IP" -e SERVER="$SERVER" \
        -v "$PWD/tests/installation:/test:ro" --entrypoint "$e" telriseinst-server "$@"
}
ablaeufe </dev/null
rc=$?

if [ "$rc" = 0 ] && [ -z "$NUR17" ]; then
    # I8 von außen: ein anderer Rechner im selben Netz erreicht telrise, aber nicht den Agent
    if ! pruefer curl -fsS -o /dev/null --max-time 5 "http://$SERVER:8080/healthz"; then
        echo "✗ I8: telrise von außen nicht erreichbar (Gegenprobe)"; rc=1
    elif pruefer curl -sS -o /dev/null --max-time 5 "http://$SERVER:9095/status" 2>/dev/null; then
        echo "✗ I8: Agent von außen unter $SERVER:9095 erreichbar"; rc=1
    else
        echo "✓ I8 Agent von außen ($SERVER:9095) nicht erreichbar, telrise (:8080) schon"
    fi
fi
[ "$rc" = 0 ] && [ -z "$NUR17" ] && { pruefer python3 -u /test/pruefer.py i9 || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i10 </dev/null || rc=1; }
if [ "$rc" = 0 ] && [ -z "$NUR17" ]; then
    # Zustand (Passwort, TOTP-Geheimnis) per stdin, nicht auf der Kommandozeile
    docker exec telriseinst-server cat /tmp/telriseinst-zustand.json | pruefer python3 -u /test/pruefer.py i11 || rc=1
    [ "$rc" = 0 ] && { ablaeufe i11_nach </dev/null || rc=1; }
fi
[ "$rc" = 0 ] && [ -z "$NUR17" ] && { ablaeufe i12 </dev/null || rc=1; }
if [ "$rc" = 0 ] && [ -z "$NUR17" ]; then
    # I13: Schlüssel der Installation von der Zentrale (Kommandozeile), per stdin an den Ablauf; danach sperren
    neu=$(docker exec telriseinst-zentrale python3 relay.py installation neu I13) || { echo "✗ I13: installation neu: $neu"; rc=1; }
    zid=$(printf '%s\n' "$neu" | sed -n 's/^Installation \([0-9a-f]\{8\}\) angelegt\.$/\1/p')
    [ "$rc" = 0 ] && { printf '%s\n' "$neu" | sed -n 's/^Schlüssel: //p' | ablaeufe i13 || rc=1; }
    if [ "$rc" = 0 ]; then
        docker exec telriseinst-zentrale python3 relay.py installation sperren "$zid" >/dev/null \
            || { echo "✗ I13: Installation $zid nicht gesperrt"; rc=1; }
        [ "$rc" = 0 ] && { ablaeufe i13_gesperrt </dev/null || rc=1; }
    fi
fi
[ "$rc" = 0 ] && [ -z "$NUR17" ] && { ablaeufe i14 </dev/null || rc=1; }
# Mit „I17“ allein: I15 und I16 überspringen (rc 2 hält alle Schritte bis I17 an, danach gilt das alte rc)
[ -n "$NUR17" ] && [ "$rc" = 0 ] && rc=2

# I15: zweiter „leerer Server“ als Standort (eigener dockerd), Test-Telefon im LAN des Standorts und im äußeren Netz
standort() {    # standort.py im Standort-Server; stdin: Kopplungscode
    docker exec -i -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" -e REGISTRY="$REGISTRY" -e NAME="$NAME" \
        -e PEBBLE_WURZEL="https://$PEBBLE_IP:15000/roots/0" telriseinst-standort python3 -u /test/standort.py "$@"
}
i15_wert() {    # Wert aus dem Zustand der Abläufe (Code, Zugänge), nur per Pipe weiter, nie auf der Kommandozeile
    i_wert i15 "$1"
}
i_wert() {      # i_wert <i15|i16> <schlüssel>[,<schlüssel> …]: ein Wert oder (mehrere Schlüssel) ein JSON-Objekt
    docker exec telriseinst-server python3 -c 'import json, sys
z = json.load(open("/tmp/telriseinst-zustand.json"))[sys.argv[1]]
k = sys.argv[2].split(",")
w = z[k[0]] if len(k) == 1 else {x: z[x] for x in k}
print(w if isinstance(w, str) else json.dumps(w))' "$1" "$2"
}
# telefone [<i15|i16> <Standort-Server>]: telefone.py; TUNNELAUS/TUNNELAN: UDP 51820 im Standort-Server verwerfen bzw.
# wieder durchlassen (in beiden Richtungen, egal wer den Tunnel aufbaut)
telefone() {
    ab=${1:-i15} srv=${2:-telriseinst-standort}
    rcdatei=$(mktemp)
    { i_wert "$ab" telefone | docker exec -i telriseinst-telefon python3 -u /test/telefone.py; echo $? >"$rcdatei"; } |
        while IFS= read -r zeile; do
            case "$zeile" in
                TUNNELAUS) printf 'table inet telriseinst-test {\n chain aus { type filter hook output priority 0; udp dport 51820 drop; udp sport 51820 drop; }\n chain ein { type filter hook input priority 0; udp sport 51820 drop; udp dport 51820 drop; }\n}\n' |
                    docker exec -i "$srv" docker exec -i telrise-standort-wg nft -f - >/dev/null 2>&1 ;;
                TUNNELAN) docker exec "$srv" docker exec telrise-standort-wg nft delete table inet telriseinst-test \
                    </dev/null >/dev/null 2>&1 ;;
                *) printf '%s\n' "$zeile" ;;
            esac
        done
    t=$(cat "$rcdatei"); rm -f "$rcdatei"
    return "${t:-1}"
}
if [ "$rc" = 0 ]; then
    echo "Standort-Server und Telefon (I15) …"
    docker network create --subnet "$LAN.0/24" telriseinst-lan >/dev/null || rc=1
    # anlage.test: Name der Zentrale (Kopplung, Abruf, WireGuard-Endpunkt); challtestsrv antwortet nur auf 8053
    [ "$rc" = 0 ] && { docker run -d --privileged --init --name telriseinst-standort --hostname telriseinst-standort \
        --network telriseinst-netz --ip "$STANDORT_IP" --add-host "$NAME:$SERVER" -e DOCKER_REGISTRY="$REGISTRY" \
        -v telriseinst-standort-docker:/var/lib/docker -v "$PWD/installation:/installation:ro" \
        -v "$PWD/tests/installation:/test:ro" telriseinst-server >/dev/null || rc=1; }
    [ "$rc" = 0 ] && { docker network connect --ip "$LAN.2" telriseinst-lan telriseinst-standort || rc=1; }
    # Der Proxy nimmt die Schnittstelle der Standardroute als LAN; die Zentrale bleibt über die direkte Route erreichbar
    [ "$rc" = 0 ] && { docker exec telriseinst-standort ip route replace default via "$LAN.1" || rc=1; }
    [ "$rc" = 0 ] && { docker run -d --init --name telriseinst-telefon --network telriseinst-lan --ip "$LAN.20" \
        -v "$PWD/tests/anlage:/anlage:ro" -v "$PWD/tests/installation:/test:ro" --entrypoint sleep telriseinst-server \
        infinity >/dev/null || rc=1; }
    [ "$rc" = 0 ] && { docker network connect --ip "$TELEFON_IP" telriseinst-netz telriseinst-telefon || rc=1; }
    i=0
    until [ "$rc" != 0 ] || docker exec telriseinst-standort docker info >/dev/null 2>&1; do
        i=$((i + 1)); [ "$i" -lt 60 ] || { echo "dockerd im Standort-Server startet nicht"; rc=1; }
        sleep 1
    done
    [ "$rc" = 0 ] || echo "✗ I15: Standort-Server oder Telefon nicht gestartet"
fi
[ "$rc" = 0 ] && { ablaeufe i15 </dev/null || rc=1; }
[ "$rc" = 0 ] && { i15_wert code | standort installieren || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i15_status </dev/null || rc=1; }
[ "$rc" = 0 ] && { telefone || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i15_nach </dev/null || rc=1; }
[ "$rc" = 0 ] && { standort reparieren </dev/null || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i15_entkoppeln </dev/null || rc=1; }
[ "$rc" = 0 ] && { standort entkoppelt </dev/null || rc=1; }
[ "$rc" = 0 ] && { i15_wert code2 | standort neu_koppeln || rc=1; }

# I16: Standort „Zentrale verbindet“ – der Standort-Server erreicht die Zentrale nur durch den Tunnel
verbindet() {   # standort_verbindet.py im dritten Server; stdin: JSON aus dem Zustand (Code nie auf der Kommandozeile)
    i_wert i16 code,verbindet,image_tag | docker exec -i -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" \
        -e REGISTRY="$REGISTRY" -e ZENTRALE_IP="$SERVER" telriseinst-standort2 python3 -u /test/standort_verbindet.py "$@"
}
if [ "$rc" = 0 ]; then
    echo "Standort-Server „Zentrale verbindet“ (I16) …"
    docker network create --subnet "$LAN2.0/24" telriseinst-lan2 >/dev/null || rc=1
    # kein --add-host: der Standort braucht den Namen der Zentrale nicht
    [ "$rc" = 0 ] && { docker run -d --privileged --init --name telriseinst-standort2 --hostname telriseinst-standort2 \
        --network telriseinst-netz --ip "$STANDORT2_IP" -e DOCKER_REGISTRY="$REGISTRY" \
        -v telriseinst-standort2-docker:/var/lib/docker -v "$PWD/installation:/installation:ro" \
        -v "$PWD/tests/installation:/test:ro" telriseinst-server >/dev/null || rc=1; }
    [ "$rc" = 0 ] && { docker network connect --ip "$LAN2.2" telriseinst-lan2 telriseinst-standort2 || rc=1; }
    [ "$rc" = 0 ] && { docker exec telriseinst-standort2 ip route replace default via "$LAN2.1" || rc=1; }
    # Sperre: neue Verbindungen zur Zentrale verwerfen, Antworten (auch auf den Tunnel der Zentrale) erlaubt. Eigene
    # Handshakes des Proxys an UDP 51820 (er kennt den Endpunkt aus dem Handshake der Zentrale) zählt die erste Regel
    # getrennt; die zweite zählt alles andere, das muss nach dem Start von install.sh bei 0 bleiben (I16 sperre).
    [ "$rc" = 0 ] && { docker exec telriseinst-standort2 sh -c "iptables -N TELRISEINST-SPERRE &&
        iptables -A TELRISEINST-SPERRE -p udp --dport 51820 -m conntrack --ctstate NEW -j DROP &&
        iptables -A TELRISEINST-SPERRE -m conntrack --ctstate NEW -j DROP &&
        iptables -I OUTPUT -d $SERVER -j TELRISEINST-SPERRE" || rc=1; }
    [ "$rc" = 0 ] && { docker network connect --ip "$LAN2.20" telriseinst-lan2 telriseinst-telefon || rc=1; }
    i=0
    until [ "$rc" != 0 ] || docker exec telriseinst-standort2 docker info >/dev/null 2>&1; do
        i=$((i + 1)); [ "$i" -lt 60 ] || { echo "dockerd im Standort-Server 2 startet nicht"; rc=1; }
        sleep 1
    done
    [ "$rc" = 0 ] || echo "✗ I16: Standort-Server nicht gestartet"
fi
[ "$rc" = 0 ] && { ablaeufe i16 </dev/null || rc=1; }
[ "$rc" = 0 ] && { verbindet falsch || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i16_adresse </dev/null || rc=1; }
[ "$rc" = 0 ] && { verbindet installieren || rc=1; }
[ "$rc" = 0 ] && { docker exec telriseinst-standort2 cat /opt/telrise-standort/wg/public.key | ablaeufe i16_status || rc=1; }
[ "$rc" = 0 ] && { telefone i16 telriseinst-standort2 || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i16_nach </dev/null || rc=1; }
[ "$rc" = 0 ] && { verbindet sperre </dev/null || rc=1; }
[ -n "$NUR17" ] && [ "$rc" = 2 ] && rc=0

# I17: Rand-Proxy im äußeren Netz, Anbieter = simuliertes Amt; der Rand erreicht die Zentrale nur durch den Tunnel
rand() {        # rand.py im Rand-Server; stdin: JSON aus dem Zustand (Code nie auf der Kommandozeile)
    docker exec -i -e ALT="$ALT" -e NEU="$NEU" -e KAPUTT="$KAPUTT" -e REGISTRY="$REGISTRY" -e ZENTRALE_IP="$SERVER" \
        -e TRAEFIK_BILD="$REGISTRY/$TRAEFIK" -e DRAUSSEN="$NETZ.0/24" -e RAND_IP="$RAND_IP" telriseinst-rand python3 -u /test/rand.py "$@"
}
# rand_telefone: rand.py telefone in telriseinst-telefon; TUNNELAUS/TUNNELAN: UDP 51820 im Rand-Server verwerfen bzw.
# wieder durchlassen
rand_telefone() {
    rcdatei=$(mktemp)
    { i_wert i17 telefone | docker exec -i telriseinst-telefon python3 -u /test/rand.py telefone; echo $? >"$rcdatei"; } |
        while IFS= read -r zeile; do
            case "$zeile" in
                TUNNELAUS) printf 'table inet telriseinst-test {\n chain aus { type filter hook output priority 0; udp dport 51820 drop; udp sport 51820 drop; }\n chain ein { type filter hook input priority 0; udp sport 51820 drop; udp dport 51820 drop; }\n}\n' |
                    docker exec -i telriseinst-rand docker exec -i telrise-rand-wg nft -f - >/dev/null 2>&1 ;;
                TUNNELAN) docker exec telriseinst-rand docker exec telrise-rand-wg nft delete table inet telriseinst-test \
                    </dev/null >/dev/null 2>&1 ;;
                *) printf '%s\n' "$zeile" ;;
            esac
        done
    t=$(cat "$rcdatei"); rm -f "$rcdatei"
    return "${t:-1}"
}
AMT_ENV=
if [ "$rc" = 0 ]; then
    echo "Rand-Server und Amt (I17) …"
    # Kennwort des Amts (AMI und Konten): nur in einer Datei (0600) und per stdin, nie auf einer Befehlszeile
    AMT_ENV=$(mktemp)
    chmod 600 "$AMT_ENV"
    printf 'AMI_SECRET=%s\nANLAGE_IP=%s\nSPRACHE=127.0.0.1:9\n' "$(openssl rand -hex 16)" "$SERVER" >"$AMT_ENV"
    docker run -d --init --name telriseinst-amt --network telriseinst-netz --ip "$AMT_IP" --env-file "$AMT_ENV" \
        -v "$PWD/tests/anlage/amt:/amt:ro" --entrypoint sh telriseinst-voicemail /amt/start.sh >/dev/null || rc=1
    [ "$rc" = 0 ] && { docker run -d --privileged --init --name telriseinst-rand --hostname telriseinst-rand \
        --network telriseinst-netz --ip "$RAND_IP" -e DOCKER_REGISTRY="$REGISTRY" \
        -v telriseinst-rand-docker:/var/lib/docker -v "$PWD/installation:/installation:ro" \
        -v "$PWD/tests/installation:/test:ro" telriseinst-server >/dev/null || rc=1; }
    # Sperre wie I16: neue Verbindungen des Rands zur Zentrale verwerfen und zählen (eigene WireGuard-Handshakes getrennt)
    [ "$rc" = 0 ] && { docker exec telriseinst-rand sh -c "iptables -N TELRISEINST-SPERRE &&
        iptables -A TELRISEINST-SPERRE -p udp --dport 51820 -m conntrack --ctstate NEW -j DROP &&
        iptables -A TELRISEINST-SPERRE -m conntrack --ctstate NEW -j DROP &&
        iptables -I OUTPUT -d $SERVER -j TELRISEINST-SPERRE" || rc=1; }
    # Mit „I17“ allein gibt es das Telefon aus I15 noch nicht: nur im äußeren Netz anlegen
    if [ "$rc" = 0 ] && ! docker inspect telriseinst-telefon >/dev/null 2>&1; then
        docker run -d --init --name telriseinst-telefon --network telriseinst-netz --ip "$TELEFON_IP" \
            -v "$PWD/tests/anlage:/anlage:ro" -v "$PWD/tests/installation:/test:ro" --entrypoint sleep telriseinst-server \
            infinity >/dev/null || rc=1
    fi
    i=0
    until [ "$rc" != 0 ] || docker exec telriseinst-rand docker info >/dev/null 2>&1; do
        i=$((i + 1)); [ "$i" -lt 60 ] || { echo "dockerd im Rand-Server startet nicht"; rc=1; }
        sleep 1
    done
    [ "$rc" = 0 ] || echo "✗ I17: Rand-Server, Amt oder Telefon nicht gestartet"
fi
[ "$rc" = 0 ] && { sed -n 's/^AMI_SECRET=//p' "$AMT_ENV" | ablaeufe i17 || rc=1; }
[ -n "$AMT_ENV" ] && rm -f "$AMT_ENV"
[ "$rc" = 0 ] && { i_wert i17 code,verbindet,image_tag | rand installieren || rc=1; }
[ "$rc" = 0 ] && { docker exec telriseinst-rand cat /opt/telrise-rand/wg/public.key | ablaeufe i17_status || rc=1; }
[ "$rc" = 0 ] && { rand_telefone || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i17_nach </dev/null || rc=1; }
[ "$rc" = 0 ] && { rand sperre </dev/null || rc=1; }
[ "$rc" = 0 ] && { ablaeufe i17_entkoppeln </dev/null || rc=1; }
[ "$rc" = 0 ] && { rand entkoppelt </dev/null || rc=1; }

if [ "$rc" != 0 ]; then
    docker exec telriseinst-server sh -c 'docker compose -p telrise --project-directory /opt/telrise logs --no-color --timestamps; cat /tmp/install-*.log' \
        >"$LOGS/dienste.log" 2>&1
    docker logs telriseinst-pebble >"$LOGS/pebble.log" 2>&1
    docker logs telriseinst-zentrale >"$LOGS/zentrale.log" 2>&1
    docker exec telriseinst-standort sh -c 'docker compose -p telrise-standort --project-directory /opt/telrise-standort logs --no-color --timestamps; cat /var/log/telrise-standort-install.log' \
        >"$LOGS/standort.log" 2>&1
    docker exec telriseinst-standort2 sh -c 'docker compose -p telrise-standort --project-directory /opt/telrise-standort logs --no-color --timestamps; cat /var/log/telrise-standort-install.log' \
        >"$LOGS/standort2.log" 2>&1
    docker exec telriseinst-rand sh -c 'docker compose -p telrise-rand --project-directory /opt/telrise-rand logs --no-color --timestamps; cat /var/log/telrise-rand-install.log' \
        >"$LOGS/rand.log" 2>&1
    docker logs telriseinst-amt >"$LOGS/amt.log" 2>&1
    echo "Protokoll der Dienste und von install.sh: $LOGS/dienste.log (Standort: $LOGS/standort.log, I16: $LOGS/standort2.log, I17: $LOGS/rand.log, $LOGS/amt.log)"
    echo "FEHLER nach $(($(date +%s) - beginn)) s"
else
    echo "Alle Abläufe grün nach $(($(date +%s) - beginn)) s"
fi
exit "$rc"
