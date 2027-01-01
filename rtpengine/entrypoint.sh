#!/bin/sh
# rtpengine für Telrise Softphone: Schnittstelle "int" (LAN-IP des Docker-Hosts), Steuerung nur lokal.
# Mit SIP_PUBLIC_IP bzw. SIP_GW_NAME zusätzlich "ext": gleiche LAN-IP, im SDP aber die öffentliche Adresse
# (Anrufe aus dem Internet, Portweiterleitung UDP RTP_PORTS am Router). Kamailio wählt sie mit direction=ext.
set -eu

PORTS="${RTP_PORTS:-40000-40199}"
# Eigener, größerer Bereich für das LAN (Schnittstelle "int"): Ein internes Gespräch braucht 8 Ports, mit Video 16.
# "ext" und "tunnel" bleiben in RTP_PORTS (Portweiterleitung am Router, Filter von telrise-wg). Leer = alles in RTP_PORTS.
INT_PORTS="${RTP_INT_PORTS:-}"
NG_PORT="${RTPENGINE_NG_PORT:-2223}"
LOG_LEVEL="${RTPENGINE_LOG_LEVEL:-6}"

# Standort-Proxy (RTPENGINE_ROLLE=standort): Schnittstellen "lan" und "tunnel" (wg_ip aus standort.json in WG_DATA);
# Kamailio am Standort wählt sie mit direction=lan/tunnel. LAN = Quelladresse der Standardroute wie bei Kamailio,
# LAN_IP nur als Überschreibung. Wartet auf Kopplung, Tunneladresse und LAN, beendet sich, wenn sich wg_ip oder das LAN
# ändern (Docker startet neu).
# Rand-Proxy (RTPENGINE_ROLLE=rand): wie der Standort, statt "lan" die Schnittstelle "ext" (Provider, Apps und
# Gegenstellen draußen): Adresse der Standardroute; öffentliche IPv4 aus der Oberfläche der Zentrale, sonst
# RAND_OEFFENTLICH. Liegt sie nicht auf dem Rechner (NAT davor), steht sie nur im SDP (ext/<Adresse der Standardroute>!<öffentlich>).
ROLLE="${RTPENGINE_ROLLE:-}"
if [ "$ROLLE" = standort ] || [ "$ROLLE" = rand ]; then
  WG_DATA="${WG_DATA:-/data/wg}"
  if [ "$ROLLE" = rand ]; then NAME=Rand-Proxy; else NAME=Standort-Proxy; fi
  IP_RE='^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}$'
  if [ -n "${LAN_IP:-}" ]; then
    printf '%s\n' "$LAN_IP" | grep -Eq "$IP_RE" || { echo "rtpengine: LAN_IP=$LAN_IP ungültig" >&2; exit 1; }
  fi
  if [ "$ROLLE" = rand ] && [ -n "${RAND_OEFFENTLICH:-}" ]; then
    printf '%s\n' "$RAND_OEFFENTLICH" | grep -Eq "$IP_RE" || { echo "rtpengine: RAND_OEFFENTLICH=$RAND_OEFFENTLICH ungültig" >&2; exit 1; }
  fi
  # Öffentliche Adresse des Rands: Oberfläche der Zentrale (Abruf, rand/oeffentlich), sonst RAND_OEFFENTLICH, sonst leer
  oeffentlich() {
    [ "$ROLLE" = rand ] || return 0
    grep -E "$IP_RE" "$WG_DATA/rand/oeffentlich" 2>/dev/null || printf %s "${RAND_OEFFENTLICH:-}"
  }
  # "<adresse>/<präfix>" im LAN (wie kamailio/entrypoint.sh)
  lan() {
    a=${LAN_IP:-$(ip -4 -o route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')}
    [ -n "$a" ] || return 1
    ip -o -4 addr show | awk -v a="$a" '{split($4, x, "/"); if (x[1] == a) {print $4; f = 1; exit}} END {exit !f}'
  }
  # wg_ip aus standort.json (kein Python im Image), nichts bei fehlender Datei oder ungültiger Adresse
  wg_ip() {
    sed -n 's/.*"wg_ip": *"\([0-9.]*\)".*/\1/p' "$WG_DATA/standort.json" 2>/dev/null | head -1 | grep -E "$IP_RE" || true
  }
  da() { hostname -I 2>/dev/null | tr ' ' '\n' | grep -qx "$1"; }
  i=0
  until W=$(wg_ip) && [ -n "$W" ] && da "$W" && L=$(lan); do
    [ $((i % 30)) = 0 ] && echo "rtpengine: $NAME wartet auf die Kopplung ($WG_DATA/standort.json), den Tunnel und das LAN"
    i=$((i + 1))
    sleep 2
  done
  OEFF=$(oeffentlich)
  if [ -n "${LAN_IP:-}" ]; then HERKUNFT="aus LAN_IP"; else HERKUNFT="Schnittstelle der Standardroute"; fi
  if [ "$ROLLE" = rand ]; then
    A=${OEFF:-${L%/*}}
    if da "$A"; then AUSSEN="ext/${A}"; else AUSSEN="ext/${L%/*}!${A}"; fi
    echo "rtpengine: Rand-Proxy, draußen ${A} (${AUSSEN}), Tunnel ${W}, RTP ${PORTS}, Steuerung 127.0.0.1:${NG_PORT}"
  else
    AUSSEN="lan/${L%/*}"
    echo "rtpengine: Standort-Proxy, LAN ${L%/*} (${L}, ${HERKUNFT}), Tunnel ${W}, RTP ${PORTS}, Steuerung 127.0.0.1:${NG_PORT}"
  fi
  rtpengine --foreground --log-stderr --table=-1 \
    --interface="${AUSSEN}" --interface="tunnel/${W}" \
    --listen-ng="127.0.0.1:${NG_PORT}" \
    --port-min="${PORTS%-*}" --port-max="${PORTS#*-}" \
    --log-level="${LOG_LEVEL}" \
    --timeout=60 --silent-timeout=21600 --final-timeout=43200 \
    --delete-delay=5 &
  RPID=$!
  trap 'kill -TERM $RPID 2>/dev/null; wait $RPID; exit 0' TERM INT
  ROUTE_WEG=0
  while kill -0 $RPID 2>/dev/null; do
    sleep 20 &
    wait $! || true
    # Standardroute kurz weg (DHCP-Erneuerung): weiterlaufen, nur eine geänderte Adresse zählt
    NEU_L=$(lan || true)
    if [ -z "$NEU_L" ]; then
      [ "$ROUTE_WEG" = 1 ] || echo "rtpengine: Standardroute fehlt - LAN unverändert ${L%/*}, läuft weiter"
      ROUTE_WEG=1
      NEU_L=$L
    else
      ROUTE_WEG=0
    fi
    if [ "$(wg_ip)" != "$W" ] || [ "$NEU_L" != "$L" ] || [ "$(oeffentlich)" != "$OEFF" ]; then
      echo "rtpengine: Tunneladresse ($WG_DATA/standort.json), LAN oder öffentliche Adresse geändert - Neustart"
      kill -TERM $RPID 2>/dev/null; wait $RPID || true
      exit 1
    fi
  done
  wait $RPID || true
  exit 1
fi

: "${HOST_IP:?HOST_IP = LAN-IP des Docker-Hosts setzen}"

# Öffentliche Adresse: fest (SIP_PUBLIC_IP) oder SIP_GW_NAME über einen öffentlichen DNS-Server
# (intern zeigt der Name auf den Docker-Host). Eine Adresse je Zeile: Der Name kann mehrere haben (zwei Rand-Proxys),
# und der DNS-Server wechselt ihre Reihenfolge, deshalb sortiert
public_ips() {
  if [ -n "${SIP_PUBLIC_IP:-}" ]; then echo "$SIP_PUBLIC_IP"; return; fi
  [ -n "${SIP_GW_NAME:-}" ] && [ -n "${SIP_PUBLIC_DOMAIN:-}" ] || return 0
  dig +short +time=3 +tries=2 @"${PUBLIC_DNS:-1.1.1.1}" A "$SIP_GW_NAME" 2>/dev/null \
    | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | sort || true
}
PUB=$(public_ips | head -1)
# Schnittstellen als Abschnitte einer Datei: nur dort gibt es Portbereiche je Schnittstelle
CONF=/tmp/rtpengine.conf
if [ -n "$INT_PORTS" ]; then
  printf '%s\n' "$INT_PORTS" | grep -Eq '^[0-9]{1,5}-[0-9]{1,5}$' || { echo "rtpengine: RTP_INT_PORTS=$INT_PORTS ungültig, z. B. 42000-43999" >&2; exit 1; }
  # Server mit öffentlicher Adresse: Telefone kommen von draußen, die Firewall des Anbieters kennt nur RTP_PORTS
  case "$HOST_IP" in
    10.*|192.168.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*) ;;
    *) INT_PORTS="" ;;
  esac
fi
{
  printf '[rtpengine]\ninterfaces-config = schnittstelle\n\n[schnittstelle-int]\naddress = %s\n' "$HOST_IP"
  [ -z "$INT_PORTS" ] || printf 'port-min = %s\nport-max = %s\n' "${INT_PORTS%-*}" "${INT_PORTS#*-}"
  [ -z "$PUB" ] || printf '\n[schnittstelle-ext]\naddress = %s\nadvertised = %s\n' "$HOST_IP" "$PUB"
} > "$CONF"

# Standorte (STANDORTE=1): Schnittstelle "tunnel" an telrise-wg (${WG_NETZ}.1, Dienst wg) für Geräte und Leitungen hinter
# den Standort-Proxys; Kamailio wählt sie mit direction=tunnel. Bis WG_WARTEN (30) s auf die Adresse warten; kommt sie
# später, beendet sich rtpengine dann (Docker startet neu, dann mit "tunnel").
WG_IP=""
TUN=""
WG_WARTET=0
# hostname -I statt ip (iproute2 fehlt im Image)
wg_da() { hostname -I 2>/dev/null | tr ' ' '\n' | grep -qx "$WG_IP"; }
if [ "${STANDORTE:-}" = 1 ]; then
  command -v hostname >/dev/null 2>&1 || {
    echo "rtpengine: hostname fehlt im Image - Tunneladresse nicht prüfbar, STANDORTE=1 geht so nicht" >&2; exit 1; }
  WG_NETZ="${WG_NETZ:-10.99.0}"
  printf '%s\n' "$WG_NETZ" | grep -Eq '^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){2}$' || {
    echo "rtpengine: WG_NETZ=$WG_NETZ ungültig: genau drei Stellen 0–255, z. B. 10.99.0" >&2; exit 1; }
  WG_IP="$WG_NETZ.1"
  i=0
  until wg_da || [ "$i" -ge "${WG_WARTEN:-30}" ]; do sleep 1; i=$((i + 1)); done
  if wg_da; then
    printf '\n[schnittstelle-tunnel]\naddress = %s\n' "$WG_IP" >> "$CONF"
    TUN="$WG_IP"
  else
    WG_WARTET=1
    echo "rtpengine: WARNUNG Tunneladresse $WG_IP fehlt (Dienst wg?) - zunächst ohne Schnittstelle tunnel" >&2
  fi
fi

echo "rtpengine: ${HOST_IP}${PUB:+, nach draußen als $PUB}${TUN:+, Standorte über $TUN}, RTP ${PORTS}${INT_PORTS:+, im LAN ${INT_PORTS}}, Steuerung 127.0.0.1:${NG_PORT}"
rtpengine --config-file="$CONF" --foreground --log-stderr \
  --table=-1 \
  --listen-ng="127.0.0.1:${NG_PORT}" \
  --port-min="${PORTS%-*}" --port-max="${PORTS#*-}" \
  --log-level="${LOG_LEVEL}" \
  --timeout=60 --silent-timeout=21600 --final-timeout=43200 \
  --delete-delay=5 &
RPID=$!
trap 'kill -TERM $RPID 2>/dev/null; wait $RPID; exit 0' TERM INT

# Öffentliche Adresse steht nicht mehr im DNS (ohne SIP_PUBLIC_IP): neu starten, damit das SDP stimmt. Jeder Neustart
# nimmt laufenden Gesprächen den Ton, deshalb nicht schon, wenn nur eine andere Adresse vorn steht
while kill -0 $RPID 2>/dev/null; do
  if [ "$WG_WARTET" = 1 ]; then
    sleep 20 &
  else
    sleep 300 &
  fi
  wait $! || true
  if [ "$WG_WARTET" = 1 ] && wg_da; then
    echo "rtpengine: Tunneladresse $WG_IP ist da - Neustart mit Schnittstelle tunnel"
    kill -TERM $RPID 2>/dev/null; wait $RPID || true
    exit 1
  fi
  if [ -z "${SIP_PUBLIC_IP:-}" ] && [ -n "$PUB" ]; then
    NEW=$(public_ips)
    if [ -n "$NEW" ] && ! printf '%s\n' "$NEW" | grep -Fqx "$PUB"; then
      echo "rtpengine: öffentliche Adresse jetzt $(printf '%s\n' "$NEW" | head -1) (vorher $PUB) - Neustart"
      kill -TERM $RPID 2>/dev/null; wait $RPID || true
      exit 1
    fi
  fi
done
wait $RPID
