#!/bin/sh
# Lasttest der Anlage ohne CME: viele simulierte Tischtelefone (UDP) mit BLF-Abos, stufenweise mehr Gespräche.
# Baut auf der Testanlage auf (eigenes Projekt und Netz), braucht Docker, keine echten Geräte.
#   tests/last/los.sh                                   60 Telefone, Ports wie ausgeliefert, bis zur Grenze
#   GROSS=1 TELEFONE=500 STUFEN="50 100 150" tests/last/los.sh    mit großen Portbereichen
#   VIDEO=1 tests/last/los.sh                           Telefone bieten zusätzlich Video an (nur Ports, kein Bild)
# Variablen: TELEFONE, BLF (Tasten je Telefon), STUFEN (gleichzeitige Gespräche), RATE (neue Anrufe je s),
#   HALTEN (s Messung je Stufe), EXTERN (Anteil der Anrufe zum Amt in Prozent), PROZESSE (des Lastgenerators),
#   ABO_RATE (neue BLF-Abos je s, 0 = alle zugleich wie nach einem Stromausfall), SHM_MB (Speicher von Kamailio),
#   BLEIBT=1 lässt die Anlage stehen (wegräumen: tests/last/los.sh --weg), OHNE_BAU=1 nimmt die vorhandenen Images.
# Ergebnis: Tabelle am Ende und $LOGS/ergebnis.json, Protokolle der Dienste daneben.
# Generator und Anlage teilen sich den Rechner: CPU-Grenzen sind deshalb zu niedrig, Portgrenzen stimmen.
cd "$(dirname "$0")/../.." || exit 1
PROJEKT=${PROJEKT:-lasttest} NETZ=${NETZ:-172.30.90}
export PROJEKT NETZ STANDORT_NETZ="${STANDORT_NETZ:-172.30.91}" RAND_NETZ="${RAND_NETZ:-172.30.92}"
export HOST_IP="$NETZ.20" SIP_DOMAIN=anlage.test TELRISE_WEB_USER=- TELRISE_WEB_PASS=-
export LOGS="${LOGS:-/tmp/$PROJEKT}"
export TELEFONE="${TELEFONE:-60}" BLF="${BLF:-5}" STUFEN="${STUFEN:-10 20 24 26 30}" RATE="${RATE:-3}" HALTEN="${HALTEN:-15}"
export EXTERN="${EXTERN:-0}" VIDEO="${VIDEO:-0}" PROZESSE="${PROZESSE:-4}"
export ABO_RATE="${ABO_RATE:-50}" SHM_MB="${SHM_MB:-64}"
if [ "${GROSS:-}" ]; then
  export LAST_RTPE_PORTS=20000-29999 LAST_AST_START=30000 LAST_AST_END=39999
else
  export LAST_RTPE_PORTS=40000-40199 LAST_AST_START=40200 LAST_AST_END=40379     # wie ausgeliefert
fi
AMI_SECRET=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n'); export AMI_SECRET
ARI_PASS=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n'); export ARI_PASS
dc() { docker compose --project-directory . -p "$PROJEKT" -f docker-compose.anlage.yml -f tests/anlage/docker-compose.test.yml \
  -f tests/last/docker-compose.last.yml "$@"; }
weg() { dc --profile test down -v --remove-orphans >/dev/null 2>&1; }
if [ "${1:-}" = --weg ]; then weg; exit 0; fi
STATS=""
ende() { [ -n "$STATS" ] && kill "$STATS" 2>/dev/null; [ "${BLEIBT:-}" ] || weg; }
trap ende EXIT
trap 'exit 130' INT TERM
weg
mkdir -p "$LOGS"; rm -f "$LOGS"/*
DIENSTE="netz anlage-web anlage-asterisk anlage-kamailio anlage-rtpengine anlage-relay"
[ "$EXTERN" = 0 ] || DIENSTE="$DIENSTE amt"
[ "${OHNE_BAU:-}" ] && BAU="" || BAU=--build
# shellcheck disable=SC2086
dc up -d $BAU --quiet-pull $DIENSTE >"$LOGS/start.log" 2>&1 || { tail -30 "$LOGS/start.log"; exit 1; }
# CPU und Speicher der Dienste, der Generator ordnet sie über die Zeit den Stufen zu
while :; do
  docker stats --no-stream --format "{{.Name}} {{.CPUPerc}} {{.MemUsage}}" 2>/dev/null | grep "^$PROJEKT-" |
    sed "s/^/$(date +%s) /" >>"$LOGS/stats.log"
done &
STATS=$!
dc --profile test run --rm --no-deps -T last python /last/last.py; rc=$?
for d in $DIENSTE; do dc logs --no-color --no-log-prefix "$d" >"$LOGS/$d.log" 2>&1; done
echo "Fehler in den Protokollen ($LOGS):"
grep -haE "ERROR|CRITICAL|WARNING|Ran out of ports|out of ports|No free port|Traceback" "$LOGS"/anlage-*.log |
  sed -E 's/^[^A-Z]*//; s/[0-9a-f]{8,}|[0-9]+/#/g' | cut -c1-170 | sort | uniq -c | sort -rn | head -12
exit $rc
