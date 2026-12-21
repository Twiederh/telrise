#!/usr/bin/env bash
# Lesende Vorprüfung für install.sh des Telrise-Servers. Ändert nichts.
# Aufruf: vorpruefung.sh [zentrale|standort|rand]   (Standard: zentrale)
art=${1:-zentrale}
ok() { printf '  OK    %s\n' "$*"; }
warn() { printf '  WARN  %s\n' "$*"; }
bad() { printf '  FEHLT %s\n' "$*"; }

echo "== Vorprüfung für: $art =="
for d in /opt/telrise /opt/telrise-standort /opt/telrise-rand; do
    [ -f "$d/.env" ] && warn "$d ist schon installiert: belegte Ports gehören dann dazu, install.sh als Reparaturlauf"
done
. /etc/os-release 2>/dev/null
case "${ID:-}:${VERSION_ID:-}" in
    debian:12 | debian:13 | ubuntu:22.04 | ubuntu:24.04) ok "System $PRETTY_NAME" ;;
    *) bad "System ${PRETTY_NAME:-unbekannt} (nötig: Debian 12/13, Ubuntu 22.04/24.04)" ;;
esac
[ "$(uname -m)" = x86_64 ] && ok "Architektur x86-64" || bad "Architektur $(uname -m) (nötig: x86-64)"

ram=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
[ "${ram:-0}" -ge 1800000 ] && ok "RAM $((ram / 1024)) MB" || bad "RAM $((${ram:-0} / 1024)) MB (nötig: 2 GB)"
ort=/opt; [ -d "$ort" ] || ort=/
platz=$(df -Pk "$ort" | awk 'NR==2 {print $4}')
[ "${platz:-0}" -ge 10000000 ] && ok "Platz unter $ort: $((platz / 1024 / 1024)) GB" \
    || bad "Platz unter $ort: $((${platz:-0} / 1024 / 1024)) GB (nötig: 10 GB)"

if ! command -v docker >/dev/null 2>&1; then
    ok "Docker nicht installiert (install.sh holt Docker CE)"
elif command -v snap >/dev/null 2>&1 && snap list docker >/dev/null 2>&1; then
    bad "Snap-Docker installiert (lehnt install.sh ab: sudo snap remove docker)"
elif dpkg -s podman-docker >/dev/null 2>&1; then
    bad "podman-docker installiert (lehnt install.sh ab)"
elif docker compose version >/dev/null 2>&1; then
    ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null) mit $(docker compose version --short 2>/dev/null | sed 's/^/Compose /')"
else
    bad "Docker ohne Compose v2 (docker.io aus der Distribution: entfernen, install.sh holt Docker CE)"
fi
command -v curl >/dev/null && ok "curl vorhanden" || warn "curl fehlt (apt-get install curl)"

case "$art" in
    standort) tcp=(5060); udp=(5060); von=40000; bis=40199 ;;
    rand) tcp=(80 443 5060 5061 5269); udp=(5060 51820); von=40000; bis=40199 ;;
    *) tcp=(80 443 5060 5061 5062 5080 ${WEB_PORT:-8080} 8091 8092); udp=(5060 5062 5064 5066 5067 5068 5074 5080); von=40000; bis=40399 ;;
esac
if ! command -v ss >/dev/null 2>&1; then
    warn "ss fehlt, Ports nicht geprüft"
else
    belegt=0
    for p in "${tcp[@]}"; do
        z=$(ss -Hltnp "sport = :$p" 2>/dev/null | head -1)
        [ -z "$z" ] || { bad "TCP $p belegt: $(grep -o 'users:(([^)]*' <<<"$z" | sed 's/users:((//')"; belegt=1; }
    done
    for p in "${udp[@]}"; do
        z=$(ss -Hlunp "sport = :$p" 2>/dev/null | head -1)
        [ -z "$z" ] || { bad "UDP $p belegt: $(grep -o 'users:(([^)]*' <<<"$z" | sed 's/users:((//')"; belegt=1; }
    done
    n=$(ss -Hlun 2>/dev/null | awk -v a=$von -v b=$bis '{n=split($4,x,":"); p=x[n]+0; if (p>=a && p<=b) c++} END {print c+0}')
    [ "$n" = 0 ] || { bad "UDP $von–$bis: $n Ports belegt"; belegt=1; }
    [ "$belegt" = 1 ] || ok "alle Ports frei"
    [ "$(id -u)" = 0 ] || warn "ohne root fehlen Prozessnamen bei belegten Ports"
fi

ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<NF;i++) if ($i=="src") print $(i+1)}')
case "$ip" in
    10.* | 192.168.* | 172.1[6-9].* | 172.2[0-9].* | 172.3[01].*) ok "Adresse $ip (privat, hinter einem Router)" ;;
    "") warn "keine Standardroute gefunden" ;;
    *) warn "Adresse $ip ist öffentlich: Verwaltung nur per SSH-Tunnel, Port 8080 in der Firewall gesperrt lassen" ;;
esac
