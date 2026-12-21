#!/bin/sh
# Leitungen vor der CME (Weg 1): Kamailio (ANLAGE=cme) mit zwei simulierten Anbietern und einer Ersatz-CME.
#   tests/trunk/los.sh            alle Abläufe TK1–TK13
#   tests/trunk/los.sh TK2 TK4    nur diese
#   BLEIBT=1 tests/trunk/los.sh   danach stehen lassen (wegräumen: tests/trunk/los.sh --weg)
# TK1 Anmeldung giganetz, TK2 Anruf über easybell (E.164, G.722, Ton in beide Richtungen), TK3 giganetz nur
# Kontoname und Anrufer 0049…, TK4 abgehend nach Absender (easybell, giganetz mit Digest, Standardleitung,
# „ablehnen“ mit 110), TK5 fremde Adressen (5065 still, 5080 403 mit F2B-Zeile), TK6 Halten mit m=video 0 … 255,
# TK7 anonymer Anrufer, TK8 kein Kennwort im Protokoll, TK9 Notruf ohne Standardleitung, TK10 Format 49… herein,
# TK11 unterdrückte Rufnummer, TK12 Anbieter ruft von einer weiteren Adresse (von Hand), TK13 Kennung im From (sipgate)
cd "$(dirname "$0")" || exit 1
NETZ=${NETZ:-198.51.100}
ERGEBNIS=$(mktemp -d /tmp/trunktest.XXXXXX)
AMI_SECRET=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
# Kennwort des Kontos bei giganetz mit Doppelpunkt und Leerzeichen (TK8: darf nirgends im Protokoll stehen)
KONTO_KENNWORT="$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n'):x $(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')"
export NETZ ERGEBNIS AMI_SECRET KONTO_KENNWORT
dc() { docker compose -p trunktest -f docker-compose.yml "$@"; }
weg() { dc --profile test down -v --remove-orphans >/dev/null 2>&1; }
if [ "${1:-}" = --weg ]; then weg; exit 0; fi
weg
[ "${BLEIBT:-}" ] || trap 'weg; rm -rf "$ERGEBNIS"' EXIT
trap 'exit 130' INT TERM
dc up -d --build --quiet-pull >/tmp/trunktest-start.log 2>&1 || { tail -30 /tmp/trunktest-start.log; exit 1; }
rcdatei=$(mktemp)
# Abläufe melden LOG: Protokolle von Kamailio und telrise ins Ergebnis legen (TK5, TK8)
{ dc run --rm -T ${ROT:+-e ROT=1} test python -u ablaeufe.py "$@"; echo $? >"$rcdatei"; } | while IFS= read -r zeile; do
  case "$zeile" in
    LOG) dc logs --no-color --no-log-prefix kamailio web >"$ERGEBNIS/.log" 2>&1; mv "$ERGEBNIS/.log" "$ERGEBNIS/log" ;;
    *) echo "$zeile" ;;
  esac
done
rc=$(cat "$rcdatei"); rm -f "$rcdatei"
if dc logs --no-color --no-log-prefix kamailio 2>&1 | grep -E "ERROR: <core>|CRITICAL|didn.t return \"ok\"" | head -5 | grep .; then rc=1; fi
if [ "$rc" -ne 0 ]; then
  dc logs --no-color --timestamps >/tmp/trunktest.log 2>&1
  echo "Protokoll der Dienste: /tmp/trunktest.log"
fi
exit "$rc"
