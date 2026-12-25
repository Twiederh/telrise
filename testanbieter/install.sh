#!/usr/bin/env bash
# Testanbieter für Telrise installieren, ändern oder restlos löschen. Linux mit Docker (fehlt es, wird es nach Rückfrage installiert).
#   curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/testanbieter/install.sh | sudo bash
#   … | sudo bash -s -- --entfernen      Container, Images, Konten und Ordner löschen
#   … | sudo bash -s -- --zeigen         Zugangsdaten und Nummern
# Einstellungen als Variable davor, z. B. sudo DOMAIN=test.example.com bash …; sie stehen danach in /opt/telrise-testanbieter/.env
set -euo pipefail
ZIEL="${ZIEL:-/opt/telrise-testanbieter}"
QUELLE="${QUELLE:-https://raw.githubusercontent.com/${TELRISE_REPO:-Twiederh/telrise}/${ZWEIG:-main}/testanbieter}"
WERTE="HOST_IP OEFFENTLICHE_IP DOMAIN KREIS VORWAHL KONTEN EINFACH NOTRUF FORMAT SIP_PORT TLS_PORT INTERN_PORT NG_PORT RTP_PORTS INTERN_RTP IMAGE_PREFIX IMAGE_ENDE"

deutsch() { case "${SPRACHE:-${LC_ALL:-${LANG:-}}}" in de*) return 0;; esac; return 1; }
w() { if deutsch; then printf '%s' "$1"; else printf '%s' "$2"; fi; }
sag() { w "$1" "$2"; echo; }
ende() { sag "Fehler: $1" "Error: $2" >&2; exit 1; }
frage() {      # ja/nein am Terminal, auch wenn das Script über eine Pipe kommt; ohne Terminal: nein
  local a=""
  { w "$1 [j/N] " "$2 [y/N] " >/dev/tty && read -r a </dev/tty; } 2>/dev/null || return 1
  case "$a" in [jJyY]*) return 0;; esac; return 1
}

[ "$(uname -s)" = Linux ] || ende "nur unter Linux" "Linux only"
[ "$(id -u)" = 0 ] || ende "bitte mit sudo aufrufen" "please run with sudo"

case "${1:-}" in
  --zeigen) (cd "$ZIEL" 2>/dev/null && docker compose run --rm --no-deps -T --entrypoint python3 konfig /opt/konfig.py --zeigen) \
              || ende "nicht installiert ($ZIEL)" "not installed ($ZIEL)"; exit 0;;
  --entfernen|--remove)
    # Nur ein Ordner, den dieses Script angelegt hat
    [ -f "$ZIEL/.telrise-testanbieter" ] || ende "$ZIEL ist keine Installation des Testanbieters" "$ZIEL is not an installation of the test provider"
    cd "$ZIEL"
    # Images nur, wenn sie erst mit dem Testanbieter kamen: Auf dem Server könnte auch eine Telrise laufen
    IMAGES="$(cat .images 2>/dev/null || true)"
    docker compose down --remove-orphans --volumes
    for i in $IMAGES; do docker image rm "$i" >/dev/null 2>&1 || true; done
    DOCKER_NEU=""; [ -f .docker-installiert ] && DOCKER_NEU=1
    cd / && rm -rf "$ZIEL"
    sag "Testanbieter gelöscht." "Test provider removed."
    [ -z "$DOCKER_NEU" ] || sag "Docker kam mit dem Testanbieter und bleibt stehen. Löschen: apt-get purge docker-ce docker-ce-cli containerd.io docker-compose-plugin docker-buildx-plugin" \
      "Docker was installed with the test provider and stays. To remove it: apt-get purge docker-ce docker-ce-cli containerd.io docker-compose-plugin docker-buildx-plugin"
    exit 0;;
  "") ;;
  *) ende "unbekannt: $1 (--entfernen, --zeigen)" "unknown: $1 (--remove, --zeigen)";;
esac

if [ -e "$ZIEL" ] && [ ! -f "$ZIEL/.telrise-testanbieter" ] && [ -n "$(ls -A "$ZIEL")" ]; then
  ende "$ZIEL gibt es schon und ist nicht leer" "$ZIEL already exists and is not empty"
fi
DOCKER_NEU=""
if ! docker compose version >/dev/null 2>&1; then
  command -v docker >/dev/null && ende "Docker ohne Compose v2 (docker compose)" "Docker without Compose v2 (docker compose)"
  frage "Docker fehlt. Von get.docker.com installieren?" "Docker is missing. Install it from get.docker.com?" || ende "Docker fehlt" "Docker is missing"
  curl -fsSL https://get.docker.com | sh
  DOCKER_NEU=1
fi

mkdir -p "$ZIEL/daten" && chmod 700 "$ZIEL/daten" && touch "$ZIEL/.telrise-testanbieter" && cd "$ZIEL"
[ -z "$DOCKER_NEU" ] || touch .docker-installiert
for f in docker-compose.yml konfig.py; do
  case "$QUELLE" in http*) curl -fsSL "$QUELLE/$f" -o "$f.neu";; *) cp "$QUELLE/$f" "$f.neu";; esac
  mv "$f.neu" "$f"
done
touch .env
for n in $WERTE; do        # nur übergebene Werte ändern, die übrigen bleiben
  [ -n "${!n+x}" ] || continue
  grep -v "^$n=" .env > .env.neu || true
  [ -z "${!n}" ] || printf '%s=%s\n' "$n" "${!n}" >> .env.neu
  mv .env.neu .env
done

wert() { local v; v="$(sed -n "s/^$1=//p" .env)"; echo "${v:-$2}"; }
if [ -z "$(docker compose ps -q kamailio 2>/dev/null)" ]; then
  for p in "$(wert SIP_PORT 5060)" "$(wert TLS_PORT 5061)" "$(wert INTERN_PORT 5070)" "$(wert NG_PORT 2233)"; do
    if ss -Hlntu "sport = :$p" 2>/dev/null | grep -q .; then
      ende "Port $p ist belegt. Anderen nehmen, z. B. SIP_PORT=5160 TLS_PORT=5161" "port $p is in use. Choose another one, e.g. SIP_PORT=5160 TLS_PORT=5161"
    fi
  done
fi

if [ ! -f .images ]; then
  : > .images
  for i in $(docker compose config --images | sort -u); do docker image inspect "$i" >/dev/null 2>&1 || echo "$i" >> .images; done
fi
[ -n "${OHNE_PULL:-}" ] || docker compose pull --quiet
docker compose up -d --force-recreate --remove-orphans
sleep 4
for d in kamailio rtpengine asterisk; do
  [ "$(docker inspect -f '{{.State.Running}} {{.RestartCount}}' "$(docker compose ps -aq "$d")" 2>/dev/null)" = "true 0" ] \
    || { docker compose logs --tail 20 "$d" >&2; ende "$d läuft nicht" "$d is not running"; }
done
docker compose run --rm --no-deps -T --entrypoint python3 konfig /opt/konfig.py --zeigen
sag "Zugangsdaten wieder anzeigen: sudo bash install.sh --zeigen, restlos löschen: sudo bash install.sh --entfernen" \
  "Show credentials again: sudo bash install.sh --zeigen, remove everything: sudo bash install.sh --remove"
sag "Anrufe ansehen: sudo docker compose --project-directory $ZIEL logs -f kamailio" "Watch calls: sudo docker compose --project-directory $ZIEL logs -f kamailio"
