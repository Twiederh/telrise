#!/bin/sh
# Lasttest auf einem echten Server: ersetzt dort die laufende Anlage vorübergehend durch eine leere mit denselben Images
# und derselben Compose-Datei (Projekt lasttest, eigene Volumes und eigenes Netz). Die Daten der Anlage bleiben unberührt.
# Nur auf dem Server in Bereitschaft benutzen: Er telefoniert in dieser Zeit nicht. Als root auf dem Server:
#   server.sh start     Anlage anhalten, Testanlage starten (EXTERN=1: auch das simulierte Amt aus /root/lasttest/amt)
#   server.sh neu       Testanlage mit leeren Volumes neu starten (nach start)
#   server.sh stop      Testanlage samt Volumes entfernen, Anlage wieder starten
# GROSS=1 größere Portbereiche. CPU und Speicher je Dienst stehen in /root/lasttest/stats.log.
set -e
ZIEL=${TELRISE_ZIEL:-/opt/telrise} ORT=/root/lasttest
wert() { sed -n "s/^$1=//p" "$ZIEL/.env" | tail -1; }
anlage() { docker compose --project-directory "$ZIEL" -f "$ZIEL/docker-compose.yml" "$@"; }
test_dc() { docker compose --project-directory "$ORT" -p lasttest -f "$ORT/docker-compose.yml" -f "$ORT/zusatz.yml" "$@"; }
case "$1" in
start)
  mkdir -p "$ORT"; chmod 700 "$ORT"
  zufall() { od -An -N16 -tx1 /dev/urandom | tr -d ' \n'; }
  umask 077
  cat >"$ORT/.env" <<EOF
IMAGE_PREFIX=$(wert IMAGE_PREFIX)
IMAGE_TAG=$(wert IMAGE_TAG)
HOST_IP=$(wert HOST_IP)
SIP_DOMAIN=$(wert HOST_IP)
NETZ=172.30.90
AMI_SECRET=$(zufall)
ARI_PASS=$(zufall)
AGENT_TOKEN=$(zufall)
EOF
  sed '/^    container_name:/d; s/^name: .*/name: lasttest/' "$ZIEL/docker-compose.yml" >"$ORT/docker-compose.yml"
  cat >"$ORT/zusatz.yml" <<'EOF'
services:
  web:
    environment: {TELRISE_ANMELDUNG: offen, AGENT_URL: ""}
  amt:                                  # simuliertes Amt der Testanlage, dasselbe Image wie Asterisk
    image: ${IMAGE_PREFIX}/telrise-voicemail:${IMAGE_TAG}
    entrypoint: ["sh", "/amt/start.sh"]
    environment: {AMI_SECRET: "${AMI_SECRET}", ANLAGE_IP: "${HOST_IP}", SPRACHE: "127.0.0.1:9091", TZ: Europe/Berlin}
    volumes: ["./amt:/amt:ro"]
    networks: {anlage: {ipv4_address: "${NETZ}.30"}}
EOF
  [ "${GROSS:-}" ] && cat >>"$ORT/zusatz.yml" <<'EOF'
  asterisk:
    ports: !override ["${HOST_IP}:40200-41199:40200-41199/udp"]
    environment: {RTP_START: "40400", RTP_END: "41199"}
EOF
  anlage stop
  trap 'echo "Start gescheitert, Anlage läuft wieder" >&2; "$0" stop' EXIT
  # shellcheck disable=SC2046
  test_dc up -d --pull never web asterisk kamailio rtpengine relay $([ "${EXTERN:-}" ] && echo amt)
  : >"$ORT/stats.log"
  nohup sh -c 'while :; do t=$(date +%s); docker stats --no-stream --format "{{.Name}} {{.CPUPerc}} {{.MemUsage}}" | sed "s/^/$t /"; done' >"$ORT/stats.log" 2>&1 &
  echo $! >"$ORT/stats.pid"
  trap - EXIT
  test_dc ps --format '{{.Name}} {{.Status}}'
  sed -n 's/^AMI_SECRET=/AMT_KENNWORT=/p' "$ORT/.env" ;;
neu)
  test_dc down -v --remove-orphans -t 3
  # shellcheck disable=SC2046
  test_dc up -d --pull never web asterisk kamailio rtpengine relay $([ "${EXTERN:-}" ] && echo amt) ;;
stop)
  [ -f "$ORT/stats.pid" ] && kill "$(cat "$ORT/stats.pid")" 2>/dev/null; rm -f "$ORT/stats.pid"
  test_dc down -v --remove-orphans || true
  anlage start
  anlage ps --format '{{.Name}} {{.Status}}' ;;
*) sed -n '2,10p' "$0"; exit 1 ;;
esac
