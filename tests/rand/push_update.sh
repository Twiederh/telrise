#!/bin/bash
# Automatisches Update des zentralen Push-Dienstes (kamailio/push_update.py) mit der echten Stack-Datei und den echten
# Images in einem Docker im Docker. GitHub und ghcr sind Attrappen (Webserver, Registry), Traefik fehlt.
#   tests/rand/push_update.sh          BLEIBT=1 lässt den Container stehen, --weg räumt auf
set -u
cd "$(dirname "$0")/../.." || exit 1
D=${D:-telrise-push-update-test}; T=$(mktemp -d)
weg() { docker rm -fv $D >/dev/null 2>&1; rm -rf "$T"; }
[ "${1:-}" != --weg ] || { weg; docker image rm $D-kamailio $D-relay >/dev/null 2>&1; exit 0; }
[ -n "${BLEIBT:-}" ] || trap weg EXIT
docker rm -fv $D >/dev/null 2>&1
A=$(printf 'a%.0s' {1..40}); B=${A//a/b}; C=${A//a/c}; F=${A//a/f}      # A, B gut, C kaputt, F noch ohne Images
FEHLER=0
ok() { echo "  ok      $*"; }
rot() { echo "  FEHLER  $*"; FEHLER=1; in_d "docker logs --tail 15 telrise-push-update" 2>&1 | sed 's/^/            /'; }
in_d() { docker exec -i $D sh -c "$1"; }
warte() { local n=$1; shift; for _ in $(seq "$n"); do in_d "$*" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }

docker build -q -t $D-kamailio kamailio >/dev/null &
docker build -q -t $D-relay push-relay >/dev/null &
wait
docker run -d --privileged --name $D -e DOCKER_TLS_CERTDIR= docker:27-dind >/dev/null || exit 1
warte 60 docker info || { echo "Docker im Docker startet nicht"; exit 1; }
docker save $D-kamailio $D-relay registry:2 | docker exec -i $D docker load >/dev/null || exit 1
in_d "docker network create proxy >/dev/null; docker run -d --network host --name reg registry:2 >/dev/null; mkdir -p /quelle
  docker run -d --network host --name web -v /quelle:/quelle --entrypoint python3 $D-kamailio -m http.server 8000 --bind 127.0.0.1 -d /quelle >/dev/null"
warte 30 "wget -qO- http://127.0.0.1:5000/v2/" || exit 1
for v in $A $B $C; do
    k=""; [ $v != $C ] || k='CMD [\"false\"]\n'
    in_d "printf 'FROM $D-relay\nENV VERSION=$v\n$k' | docker build -q -t 127.0.0.1:5000/t/telrise-push-relay:$v - >/dev/null
      printf 'FROM $D-kamailio\nENV VERSION=$v\n' | docker build -q -t 127.0.0.1:5000/t/telrise-kamailio:$v - >/dev/null
      for i in telrise-push-relay telrise-kamailio; do docker push -q 127.0.0.1:5000/t/\$i:$v >/dev/null; [ $v = $A ] || docker rmi 127.0.0.1:5000/t/\$i:$v >/dev/null; done"
done
for v in $A $B $C; do
    mkdir -p "$T/$v"
    python3 - push-zentrale/docker-compose.yml >"$T/$v/docker-compose.yml" <<'E'
import re, sys
t = open(sys.argv[1], encoding="utf-8").read().replace("interval: 30s", "interval: 3s")
t = re.sub(r"(?m)^( *)UPDATE_ZEIT: .*$", lambda m: m[0] + "".join(f'\n{m[1]}{k}: "{w}"' for k, w in
           (("UPDATE_TAKT", 1), ("UPDATE_ABFRAGE", 2), ("UPDATE_PRUEFEN", 50))), t)
i = t.index("container_name: telrise-push-update")       # Host-Netz nur hier: Registry und Webserver sind auf 127.0.0.1
print(t[:i] + t[i:].replace("    restart:", "    network_mode: host\n    restart:", 1), end="")
E
done
docker cp "$T/." $D:/quelle >/dev/null

laeuft() { echo "[ \"\$(docker inspect -f '{{.Config.Image}} {{.State.Status}}' telrise-push-$1)\" = '127.0.0.1:5000/t/$2:$3 running' ]"; }
github() { local j="" v; for v in "$@"; do j="$j,{\"sha\":\"$v\"}"; done; in_d "echo '[${j#,}]' >/quelle/commits.json"; }
P=/var/lib/docker/volumes/push
wunsch() { in_d "echo '$1' >${P}_wunsch/_data/update.json"; }
stand() { echo "grep -q '\"stand\": \"$1\"' ${P}_stand/_data/update.json"; }

github $A
in_d "mkdir /p && cd /p && cp /quelle/$A/docker-compose.yml c.yml
  printf \"IMAGE_PREFIX=127.0.0.1:5000/t\nIMAGE_TAG=$A\nPUSH_HOST=push.example.test\nOIDC_ISSUER=https://id.example.test\nOIDC_CLIENT_ID=x\nOIDC_CLIENT_SECRET='geheim\\\$1'\nUPDATE_ZEIT=00:00-00:00\nUPDATE_QUELLE=http://127.0.0.1:8000\n\" >.env
  docker compose -p push -f c.yml up -d --quiet-pull; cd /; rm -rf /p" >/dev/null 2>&1
warte 30 "$(stand aktuell)" && ok "Version A gestartet, aktuell" || rot "Version A"
in_d "docker exec telrise-push-zentrale sh -c 'echo bleibt >/data/probe && touch /wunsch/x && ! touch /stand/x 2>/dev/null'" && ok "Rechte der Volumes" || rot "Rechte der Volumes"
wunsch '{"auto": false}'; github $F $B $A
warte 15 "$(stand aus)" && in_d "$(laeuft zentrale telrise-push-relay $A)" && ok "ausgeschaltet: kein Update" || rot "Update trotz aus"
wunsch '{"auto": true}'
warte 90 "$(laeuft update telrise-kamailio $B) && $(laeuft zentrale telrise-push-relay $B) && $(laeuft fail2ban telrise-kamailio $B) && $(stand aktuell)" && ok "Update auf B (F ohne Images übergangen), samt eigenem Dienst" || rot "kein Update auf B"
[ "$(in_d "docker exec telrise-push-zentrale printenv OIDC_CLIENT_SECRET PUBLIC_URL; docker exec telrise-push-zentrale cat /data/probe" | tr '\n' ' ')" = 'geheim$1 https://push.example.test bleibt ' ] && ok "Daten und Einstellungen bleiben" || rot "Daten oder Einstellungen verloren"
in_d "docker exec telrise-push-zentrale cat /stand/update.json; docker logs telrise-push-update 2>&1" | grep -q geheim && rot "Secret sichtbar" || ok "kein Secret in Stand und Protokoll"
github $C $B $A
warte 100 "$(stand zurueck) && $(laeuft zentrale telrise-push-relay $B)" && ok "kaputte Version C: zurück auf B" || rot "kein Rückweg"
github $B $A
warte 15 "$(stand aktuell)" || rot "nach dem Rückweg nicht aktuell"
github $A; sleep 5
in_d "$(laeuft zentrale telrise-push-relay $B)" && [ "$(in_d "docker ps -aq --filter name=telrise-push- | wc -l" | tr -d ' ')" = 3 ] && ok "nie zurück auf eine ältere, keine übrigen Container" || rot "falsche Version oder Container übrig"
[ $FEHLER = 0 ] && echo "alles ok" || echo "FEHLER"
exit $FEHLER
