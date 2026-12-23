#!/bin/bash
# Automatisches Update des Rand-Proxys (kamailio/rand_update.py) mit den echten Stack-Dateien in einem Docker im Docker.
# Das Image telrise-kamailio ist echt (Docker-CLI, rand_update.py), die Dienste darin sind Attrappen (update_attrappe.py):
# geprüft wird nur der Weg des Updates, nicht Kamailio, rtpengine oder der Tunnel.
#   tests/rand/update.sh [installation] [portainer]     BLEIBT=1 lässt den Container stehen, --weg räumt auf
set -u
cd "$(dirname "$0")/../.." || exit 1
D=${D:-telrise-rand-update-test}; T=$(mktemp -d)
weg() { docker rm -fv $D >/dev/null 2>&1; rm -rf "$T"; }
[ "${1:-}" != --weg ] || { weg; docker image rm $D-kamailio $D-attrappe >/dev/null 2>&1; exit 0; }
[ -n "${BLEIBT:-}" ] || trap weg EXIT
docker rm -fv $D >/dev/null 2>&1
A=$(printf 'a%.0s' {1..40}); B=${A//a/b}; C=${A//a/c}; E=${A//a/d}; F=${A//a/f}      # A, B gut, C kaputt, E ohne Dienst update, F ohne Images
FEHLER=0
ok() { echo "  ok      $*"; }
rot() { echo "  FEHLER  $*"; FEHLER=1; in_d "docker logs --tail 15 telrise-rand-update" 2>&1 | sed 's/^/            /'; }
in_d() { docker exec -i $D sh -c "$1"; }
warte() { local n=$1; shift; for _ in $(seq "$n"); do in_d "$*" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }

echo "Images bauen"
docker build -q -t $D-kamailio kamailio >/dev/null || exit 1
docker build -q -t $D-attrappe --build-arg BASIS=$D-kamailio -f tests/rand/update.Dockerfile tests/rand >/dev/null || exit 1
docker run -d --privileged --name $D -e DOCKER_TLS_CERTDIR= docker:27-dind >/dev/null || exit 1
warte 60 docker info || { echo "Docker im Docker startet nicht"; exit 1; }
docker save $D-attrappe registry:2 | docker exec -i $D docker load >/dev/null || exit 1
in_d "docker run -d --network host --name reg registry:2 >/dev/null; mkdir -p /quelle; docker run -d --network host --name web -v /quelle:/quelle --entrypoint python3 $D-attrappe -m http.server 8000 --bind 127.0.0.1 -d /quelle >/dev/null"
warte 30 "wget -qO- http://127.0.0.1:5000/v2/" || exit 1
for v in $A $B $C $E; do
    in_d "printf 'FROM $D-attrappe\nENV VERSION=$v\n' | docker build -q -t x - >/dev/null; for i in telrise-kamailio telrise-rtpengine telrise-push-relay; do docker tag x 127.0.0.1:5000/t/\$i:$v; docker push -q 127.0.0.1:5000/t/\$i:$v >/dev/null; docker rmi 127.0.0.1:5000/t/\$i:$v >/dev/null; done; docker rmi x >/dev/null"
done
for v in $A $B $C $E $F; do
    mkdir -p "$T/$v"
    for f in docker-compose.rand.yml docker-compose.rand.portainer.yml; do
        sed 's/^\( *\)UPDATE_ART: .*/&\
\1UPDATE_TAKT: "2"\
\1UPDATE_RUHE: "3"\
\1UPDATE_PRUEFEN: "45"/' installation/$f >"$T/$v/$f"
    done
    { cat installation/traefik/rand.yml; echo "# $v"; } >"$T/$v/rand.yml"
done
for f in "$T/$E"/*.yml; do sed -i.bak 's/container_name: telrise-rand-update/container_name: alt/' "$f"; rm "$f.bak"; done
docker cp "$T/." $D:/quelle >/dev/null

laeuft() { echo "[ \"\$(docker inspect -f '{{.Config.Image}} {{.State.Status}}' telrise-rand-$1)\" = '127.0.0.1:5000/t/$2:$3 running' ]"; }
vorgabe() { in_d "printf '{\"ziel\": \"$1\", \"auto\": $2, \"jetzt\": $3}' >$WG/rand/update.json"; }
stand() { echo "grep -q '\"stand\": \"$1\"' $ZU/update.json"; }

lauf() {
    local art=$1; echo "== $art"
    if [ "$art" = installation ]; then
        WG=/opt/telrise-rand/wg; ZU=$WG/zustand; EXTRA=traefik
        in_d "mkdir -p /opt/telrise-rand/traefik && cd /opt/telrise-rand && cp /quelle/$A/docker-compose.rand.yml docker-compose.yml && cp /quelle/$A/rand.yml traefik/ && install -d -m 0700 wg && mkdir -p wg/rand/traefik wg/zustand
          printf '# Kommentar bleibt\nIMAGE_PREFIX=127.0.0.1:5000/t\nIMAGE_TAG=$A\nTRAEFIK_IMAGE=$D-attrappe\nUPDATE_QUELLE=http://127.0.0.1:8000\nRAND_OEFFENTLICH=203.0.113.9\n' >.env; chmod 600 .env
          docker compose up -d --quiet-pull >/dev/null 2>&1"
    else
        EXTRA=weg-aussen
        # wie Portainer: eigener Stack-Name, Dateien nur dort (danach gelöscht)
        in_d "docker network create proxy >/dev/null; mkdir /p && cd /p && cp /quelle/$A/docker-compose.rand.portainer.yml c.yml
          printf 'IMAGE_PREFIX=127.0.0.1:5000/t\nIMAGE_TAG=$A\nRAND_HOST=sip.example.test\nUPDATE_QUELLE=http://127.0.0.1:8000\nRAND_OEFFENTLICH=203.0.113.9\n' >.env
          docker compose -p meinstack -f c.yml up -d --quiet-pull >/dev/null 2>&1; cd /; rm -rf /p"
        WG=$(in_d "docker volume inspect -f '{{.Mountpoint}}' meinstack_wg"); ZU=$(in_d "docker volume inspect -f '{{.Mountpoint}}' meinstack_zustand")
        in_d "mkdir -p $WG/rand"
    fi
    warte 20 "$(laeuft update telrise-kamailio $A)" && ok "Version A gestartet" || rot "Version A startet nicht"
    vorgabe $A true 0; warte 15 "$(stand aktuell)" && ok "aktuell gemeldet" || rot "kein Stand aktuell"

    in_d "touch $WG/CALLS"; vorgabe $B true 0
    warte 20 "$(stand wartet_gespraech)" && ok "wartet auf das Ende des Gesprächs" || rot "wartet nicht"
    sleep 5; in_d "$(laeuft kamailio telrise-kamailio $A)" && ok "im Gespräch kein Update" || rot "Update im Gespräch"
    in_d "rm $WG/CALLS"
    warte 120 "$(laeuft update telrise-kamailio $B) && $(stand aktuell)" && ok "Update auf B samt eigenem Dienst" || rot "kein Update auf B"
    in_d "$(laeuft rtpengine telrise-rtpengine $B) && $(laeuft relay telrise-push-relay $B) && $(laeuft xmpp telrise-kamailio $B)" && ok "alle Dienste auf B" || rot "Dienste nicht auf B"
    in_d "docker inspect telrise-rand-rtpengine | grep -q RAND_OEFFENTLICH=203.0.113.9" && ok "Einstellungen bleiben" || rot "Einstellungen verloren"
    [ "$(in_d "docker ps -aq --filter name=telrise-rand- | wc -l" | tr -d ' ')" = "$ANZAHL" ] && ok "keine übrigen Container" || rot "Container übrig: $(in_d "docker ps -a --format '{{.Names}}'" | tr '\n' ' ')"
    if [ "$art" = installation ]; then
        in_d "grep -q '# $B' /opt/telrise-rand/traefik/rand.yml && docker exec telrise-rand-traefik grep -q '# $B' /etc/traefik/traefik.yml && grep -q '^# Kommentar bleibt' /opt/telrise-rand/.env && grep -q '^IMAGE_TAG=$B' /opt/telrise-rand/.env" && ok "rand.yml und .env" || rot "rand.yml oder .env falsch"
        in_d "docker inspect -f '{{range .Mounts}}{{.Source}} {{end}}' telrise-rand-wg | grep -q /opt/telrise-rand/wg" && ok "Ordner ./wg derselbe" || rot "falscher Ordner"
    else
        in_d "[ \"\$(docker inspect -f '{{index .Config.Labels \"com.docker.compose.project\"}}' telrise-rand-wg)\" = meinstack ]" && ok "gleicher Stack" || rot "anderer Stack"
    fi

    vorgabe $C true 0
    warte 150 "$(stand zurueck) && $(laeuft kamailio telrise-kamailio $B)" && ok "kaputte Version C: zurück auf B" || rot "kein Rückweg"
    in_d "$(laeuft $EXTRA "$([ $art = installation ] && echo x || echo telrise-kamailio)" $B) || [ $art = installation ]" && ok "übrige Dienste auf B" || rot "übrige Dienste"
    sleep 6; in_d "$(stand zurueck)" && ok "kein sofortiger neuer Versuch" || rot "versucht es sofort wieder"

    vorgabe $F true 0; warte 30 "$(stand image)" && ok "fehlende Images: nichts geändert" || rot "fehlende Images"
    vorgabe $E true 0; warte 30 "$(stand zu_alt)" && ok "Version ohne Dienst update: nichts geändert" || rot "Version ohne Dienst update"
    in_d "$(laeuft kamailio telrise-kamailio $B)" || rot "Version nicht mehr B"

    vorgabe $A false 0; warte 15 "$(stand aus)" && sleep 6 && in_d "$(laeuft kamailio telrise-kamailio $B)" && ok "ausgeschaltet: kein Update" || rot "Update trotz aus"
    in_d "touch $WG/HALT"; in_d "touch -d '2020-01-01 00:00' $WG/abruf.ok"; vorgabe $A false 7
    warte 15 "$(stand wartet_zentrale)" && ok "Notbetrieb: wartet" || rot "wartet nicht auf die Zentrale"
    in_d "rm $WG/HALT"
    # mitten im Update beendet: beim nächsten Start zurück
    warte 60 "$(stand laeuft) && $(laeuft kamailio telrise-kamailio $A)" || rot "Jetzt aktualisieren wirkt nicht"
    in_d "docker restart -t 0 telrise-rand-update >/dev/null"
    warte 60 "$(stand aus) && $(laeuft kamailio telrise-kamailio $B)" && ok "unterbrochenes Update: zurück auf B" || rot "unterbrochen, nicht zurück"
    vorgabe $A false 8
    warte 120 "$(laeuft update telrise-kamailio $A) && $(stand aktuell)" && ok "Jetzt aktualisieren (auch rückwärts auf A)" || rot "Jetzt aktualisieren"
    in_d "docker rm -f \$(docker ps -aq --filter name=telrise-rand-) >/dev/null; docker volume prune -af >/dev/null"
}
[ $# -gt 0 ] || set -- installation portainer
for x in "$@"; do ANZAHL=8; [ "$x" = installation ] || ANZAHL=9; lauf "$x"; done
[ $FEHLER = 0 ] && echo "alles ok" || echo "FEHLER"
exit $FEHLER
