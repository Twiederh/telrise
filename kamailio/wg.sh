#!/bin/sh
# Dienst wg: WireGuard-Tunnel zwischen der Zentrale und den Standort-Proxys (Kamailio-Image, Host-Netz, NET_ADMIN).
#   wg.sh zentrale   telrise-wg = ${WG_NETZ}.1/24, UDP 51820, Peers aus ${WG_DATA}/peers.conf (schreibt telrise)
#   wg.sh standort   telrise-wg = Tunneladresse aus ${WG_DATA}/standort.json (Kopplung), ein Peer: die Zentrale;
#                    dazu standort_abruf.py (Notruf-Daten von der Zentrale, alle 60 s)
#   wg.sh rand       Rand-Proxy (R1): wie standort (die Zentrale verbindet sich, fester ListenPort 51820), der Abruf
#                    schreibt zusätzlich die Rand-Dateien nach ${WG_DATA}/rand/; Filter außen: UDP 51820 ausdrücklich
# Beide übernehmen Änderungen alle 10 s per wg syncconf. Die Schlüssel entstehen beim ersten Start im Volume
# (private.key 0600, public.key); die Zentrale legt den öffentlichen Schlüssel zusätzlich als zentrale.pub für telrise ab
# und schreibt in jedem Takt status.json (letzter Handshake je Peer) für telrise.
# telrise-wg und die nft-Tabelle bleiben beim Anhalten stehen: Wird der Dienst neu erzeugt (Update, Einstellung), läuft der
# Tunnel im Kernel weiter, und der nächste Start übernimmt das eigene telrise-wg. Entfernt werden beide nur an der Zentrale
# ohne Standorte. Im Tunnel kommt nur SIP (TCP 5060) und RTP (UDP RTP_PORTS) an, weitergeleitet wird nichts außer
# (nur Zentrale) TCP ${WG_NETZ}.1:8091 per DNAT an telrise (WG_WEB_ZIEL = <IPv4>:<Port>, dort nur koppeln und daten der
# Standort-Proxys, standort_proxy.TunnelWeg) und TCP ${WG_NETZ}.1:8098 an die Videobrücke (WG_KONFERENZ_ZIEL, Webinar im
# Browser über den Proxy, dort gilt nur der Code aus dem Link, konferenz/webinar.py).
# „Zentrale verbindet“ (Standort): standort.json ohne endpunkt = Peer der Zentrale ohne Endpoint, fester ListenPort 51820
# (die Zentrale verbindet sich dorthin). Liegt vorlaeufig.key im Ordner (install.sh, aus dem Kopplungscode abgeleitet),
# trägt telrise-wg diesen Schlüssel statt private.key, bis install.sh die Datei nach der Kopplung löscht (Wechsel im
# nächsten Takt per syncconf, ohne Neustart).
# Zwei Server (Redundanz): Der Zweitserver trägt den Schlüssel des Hauptservers (haupt.key, schreibt telrise) und dieselbe
# Tunneladresse. Für die Proxys ist er damit dieselbe Zentrale. Peers hat nur der aktive Server (in Bereitschaft ist
# peers.conf leer, der Tunnel schweigt); beim Umschalten baut der andere die Tunnel auf, WireGuard folgt ihm von selbst.
set -eu

ROLLE="${1:-zentrale}"
WG_DATA="${WG_DATA:-/data/push/wg}"
WG_NETZ="${WG_NETZ:-10.99.0}"
WG_IF=telrise-wg
WG_PORT=51820
TAKT="${WG_TAKT:-10}"
CONF="${WG_CONF:-/run/telrise-wg.conf}"     # überschreibbar nur für tests/test_wg_sh.py
RTP_PORTS="${RTP_PORTS:-40000-40199}"   # Bereich der rtpengine dieser Rolle (wie rtpengine/entrypoint.sh)
TUNNEL_WEB_PORT=8091                     # telrise durch den Tunnel (standort_proxy.TUNNEL_WEB_PORT)
WG_WEB_ZIEL="${WG_WEB_ZIEL:-}"           # Zentrale: Ziel des DNAT (telrise im Docker-Netz bzw. HOST_IP), leer = kein Weg
KONFERENZ_PORT=8098                      # Webinar durch den Tunnel (standort_abruf.KONFERENZ_PORT, konferenz/webinar.py)
WG_KONFERENZ_ZIEL="${WG_KONFERENZ_ZIEL:-}"   # Zentrale: Videobrücke im Docker-Netz, leer = kein Weg
HILFE="${WG_HILFE:-/usr/local/bin/wg_hilfe.py}"
ABRUF_SKRIPT="${WG_ABRUF:-/usr/local/bin/standort_abruf.py}"

log() { echo "wg: $*"; }

case "$ROLLE" in zentrale|standort|rand) ;; *) log "Rolle $ROLLE unbekannt (zentrale, standort oder rand)"; exit 2 ;; esac
# WG_NETZ: genau drei Oktette 0–255 (das vierte vergeben Zentrale .1 und telrise für die Standorte)
netz_ok() {
  printf '%s\n' "$1" | grep -Eq '^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){2}$'
}
netz_ok "$WG_NETZ" || { log "WG_NETZ=$WG_NETZ ungültig: genau drei Stellen 0–255, z. B. 10.99.0"; exit 2; }
printf '%s\n' "$RTP_PORTS" | grep -Eq '^[0-9]{1,5}-[0-9]{1,5}$' || { log "RTP_PORTS=$RTP_PORTS ungültig, z. B. 40000-40199"; exit 2; }
for ziel in "$WG_WEB_ZIEL" "$WG_KONFERENZ_ZIEL"; do
  [ -z "$ziel" ] || printf '%s\n' "$ziel" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}:[0-9]{1,5}$' \
    || { log "WG_WEB_ZIEL bzw. WG_KONFERENZ_ZIEL=$ziel ungültig, z. B. 172.31.0.11:8091"; exit 2; }
done

# Gehört telrise-wg uns? Nur dann wird es gelöscht oder neu angelegt: Im Host-Netz könnte ein fremdes liegen.
# (Nicht wg0: so heißt oft ein eigenes VPN des Betreibers.)
# Eigen: der Schlüssel aus private.key oder vorlaeufig.key, oder der zuletzt von uns gesetzte (if.pub; Neustart
# zwischen dem Löschen von vorlaeufig.key und dem nächsten Abgleich).
unser_if() {
  ist=$(wg show "$WG_IF" private-key 2>/dev/null) || return 1
  for k in private.key haupt.key vorlaeufig.key; do
    [ -s "$WG_DATA/$k" ] && [ "$ist" = "$(cat "$WG_DATA/$k")" ] && return 0
  done
  [ -s "$WG_DATA/if.pub" ] && [ "$(wg show "$WG_IF" public-key 2>/dev/null)" = "$(cat "$WG_DATA/if.pub")" ]
}
# Schlüssel für telrise-wg: am Standort (und Rand) der vorläufige, solange vorlaeufig.key da ist; am Zweitserver der des
# Hauptservers
aktiver_schluessel() {
  if [ "$ROLLE" != zentrale ] && [ -s "$WG_DATA/vorlaeufig.key" ]; then echo "$WG_DATA/vorlaeufig.key"
  elif [ "$ROLLE" = zentrale ] && [ -s "$WG_DATA/haupt.key" ]; then echo "$WG_DATA/haupt.key"
  else echo "$WG_DATA/private.key"; fi
}
# telrise-wg ohne privaten Schlüssel: Rest eines abgebrochenen Starts (zwischen "ip link add" und syncconf), gilt als eigen
rest_ohne_schluessel() {
  [ "$(wg show "$WG_IF" private-key 2>/dev/null)" = "(none)" ]
}
if_weg() {
  if ip link show "$WG_IF" >/dev/null 2>&1; then
    if unser_if || rest_ohne_schluessel; then ip link del "$WG_IF"; log "$WG_IF entfernt"
    else log "$WG_IF gehört nicht zu diesem Dienst, bleibt unberührt"; return 1; fi
  fi
}

# Übergang von cme-web (bis 1.0): Die Schnittstelle hieß cme-wg. Gehört sie uns, weg damit samt Filter, sonst belegt sie
# UDP 51820 und die Tunneladresse.
if ip link show cme-wg >/dev/null 2>&1; then
  _neu_if=$WG_IF; WG_IF=cme-wg
  if unser_if || rest_ohne_schluessel; then
    ip link del cme-wg && log "alte Schnittstelle cme-wg entfernt"
    nft delete table inet cme-wg 2>/dev/null || true
  else log "cme-wg gehört nicht zu diesem Dienst, bleibt unberührt"; fi
  WG_IF=$_neu_if
fi

if [ "$ROLLE" = zentrale ] && [ "${STANDORTE:-}" != 1 ]; then
  # Installation ohne Standorte: nichts tun. Exit 0, restart: on-failure startet den Dienst nicht neu.
  if_weg || true
  nft delete table inet telrise-wg 2>/dev/null || true
  log "keine Standorte (STANDORTE nicht 1), Dienst ruht"
  exit 0
fi

schluessel() {
  # Ordner gehört dem Besitzer des Volumes (telrise, uid 10001), sonst kann telrise peers.conf nicht schreiben
  if [ ! -d "$WG_DATA" ]; then
    mkdir -p "$WG_DATA"
    chown "$(stat -c %u:%g "$(dirname "$WG_DATA")")" "$WG_DATA"
  fi
  if [ ! -s "$WG_DATA/private.key" ]; then
    (umask 077 && wg genkey >"$WG_DATA/.private.key.tmp") && mv "$WG_DATA/.private.key.tmp" "$WG_DATA/private.key"
    log "neues Schlüsselpaar erzeugt"
  fi
  chmod 600 "$WG_DATA/private.key"
  # telrise gibt ihn dem Zweitserver weiter (Besitzer wie der Ordner)
  [ "$ROLLE" != zentrale ] || chown "$(stat -c %u:%g "$WG_DATA")" "$WG_DATA/private.key" 2>/dev/null || true
  wg pubkey <"$WG_DATA/private.key" >"$WG_DATA/.public.key.tmp" && mv "$WG_DATA/.public.key.tmp" "$WG_DATA/public.key"
  chmod 644 "$WG_DATA/public.key"
}

# Genau diese IPv4-Adresse an telrise-wg; eine gleiche bleibt unberührt (bestehende Verbindungen laufen weiter)
adresse_setzen() {   # $1 = Adresse mit /24
  ip addr replace "$1" dev "$WG_IF"
  for a in $(ip -4 -o addr show dev "$WG_IF" | awk '{print $4}'); do
    [ "$a" = "$1" ] || ip addr del "$a" dev "$WG_IF"
  done
}

anlegen() {   # $1 = eigene Adresse mit /24
  if ip link show "$WG_IF" >/dev/null 2>&1; then
    if unser_if; then
      # vom vorigen Lauf (Dienst neu erzeugt): weiterbenutzen, Peers gleicht syncconf ab, der Tunnel bleibt stehen
      adresse_setzen "$1"
      ip link set "$WG_IF" up
      log "$WG_IF mit $1 übernommen"
      return
    fi
    if rest_ohne_schluessel; then
      ip link del "$WG_IF"
      log "$WG_IF ohne Schlüssel (Rest eines abgebrochenen Starts) entfernt"
    else
      log "Abbruch: $WG_IF ist schon belegt (gehört nicht zu diesem Dienst)"
      exit 1
    fi
  fi
  ip link add "$WG_IF" type wireguard
  ip addr add "$1" dev "$WG_IF"
  ip link set "$WG_IF" up
  log "$WG_IF mit $1 angelegt"
}

# Filter für den Tunnel (beide Rollen, bei jedem Start neu): nichts von oder nach telrise-wg weiterleiten (kein Weg von
# Standort zu Standort, keiner in Docker-Netze; Kamailio und rtpengine laufen im Host-Netz). Aus telrise-wg nur Antworten,
# Ping, SIP (TCP 5060) und RTP (UDP RTP_PORTS) annehmen. Rand: außen UDP 51820 ausdrücklich erlauben (die Zentrale
# verbindet sich dorthin; die Richtlinie ist accept, die Regel hält das fest, falls jemand sie verschärft).
vpn_port() {
  [ "$ROLLE" = zentrale ] || return 0
  grep -Ex '[1-9][0-9]{3,4}' "$WG_DATA/vpn-port" 2>/dev/null | head -n 1 || true
}
filter() {
  web_vor=""; web_fw=""; web_ein=""; aussen=""
  if [ "$ROLLE" = rand ]; then
    aussen="
    iifname != \"$WG_IF\" udp dport $WG_PORT accept"
  fi
  if [ "$ROLLE" = zentrale ] && [ -n "$WG_WEB_ZIEL" ]; then
    # nur die per DNAT umgeleitete Verbindung an <WG_NETZ>.1:8091 (beide Richtungen), sonst nichts aus dem Tunnel
    web_ct="ct status dnat ct original ip daddr $WG_NETZ.1 meta l4proto tcp ct original proto-dst $TUNNEL_WEB_PORT accept"
    web_vor="chain vorher {
    type nat hook prerouting priority dstnat; policy accept;
    iifname \"$WG_IF\" ip daddr $WG_NETZ.1 tcp dport $TUNNEL_WEB_PORT dnat ip to $WG_WEB_ZIEL"
    if [ -n "$WG_KONFERENZ_ZIEL" ]; then
      web_vor="$web_vor
    iifname \"$WG_IF\" ip daddr $WG_NETZ.1 tcp dport $KONFERENZ_PORT dnat ip to $WG_KONFERENZ_ZIEL"
      web_ct="$web_ct
    ct status dnat ct original ip daddr $WG_NETZ.1 meta l4proto tcp ct original proto-dst $KONFERENZ_PORT accept"
    fi
    web_vor="$web_vor
  }"
    web_fw=$web_ct
    web_ein=$web_ct
  fi
  # VPN der Cisco-Telefone über den Proxy (rand_vpn.py → ocserv): Port schreibt telrise, leer = aus
  VPN_PORT=$(vpn_port)
  [ -n "$VPN_PORT" ] && web_ein="$web_ein
    ip daddr $WG_NETZ.1 tcp dport $VPN_PORT accept
    ip daddr $WG_NETZ.1 udp dport 443 accept"
  nft -f - <<EOF
table inet telrise-wg
delete table inet telrise-wg
table inet telrise-wg {
  $web_vor
  chain forward {
    type filter hook forward priority 0; policy accept;
    $web_fw
    iifname "$WG_IF" drop
    oifname "$WG_IF" drop
  }
  chain input {
    type filter hook input priority 0; policy accept;
    iifname "$WG_IF" jump tunnel$aussen
  }
  chain tunnel {
    ct state established,related accept
    $web_ein
    icmp type echo-request accept
    tcp dport 5060 accept
    udp dport $RTP_PORTS accept
    drop
  }
}
EOF
}

# Für telrise (Statusseite, Mail): letzter Handshake je Peer (Epoche, 0 = nie), atomar, lesbar für uid 10001
status_schreiben() {
  hs=$(wg show "$WG_IF" latest-handshakes 2>/dev/null) || return 0
  # Zwei Rand-Proxys (rand-pruefen schreibt telrise): antwortet ihr Kamailio durch den Tunnel?
  da=""
  if [ "$ROLLE" = zentrale ] && [ -s "$WG_DATA/rand-pruefen" ]; then
    da=$(python3 "$HILFE" erreichbar <"$WG_DATA/rand-pruefen" 2>/dev/null) || da=""
  fi
  {
    printf '{"zeit": %s, "peers": {' "$(date +%s)"
    printf '%s\n' "$hs" | awk '$1 ~ /^[A-Za-z0-9+\/]+=*$/ && $2 ~ /^[0-9]+$/ {printf "%s\"%s\": %s", (n++ ? ", " : ""), $1, $2}'
    if [ -n "$da" ]; then printf '}, "erreichbar": %s}\n' "$da"; else printf '}}\n'; fi
  } >"$WG_DATA/.status.json.tmp" && chmod 644 "$WG_DATA/.status.json.tmp" && mv "$WG_DATA/.status.json.tmp" "$WG_DATA/status.json"
}

# syncconf übernimmt nur geänderte Peers, bestehende Verbindungen bleiben
abgleichen() {   # $1 = Text der Peers, $2 = fest: ListenPort 51820 (Standort, die Zentrale verbindet)
  (umask 077 && {
    printf '[Interface]\nPrivateKey = %s\n' "$(cat "$(aktiver_schluessel)")"
    if [ "$ROLLE" = zentrale ] || [ "${2:-}" = fest ]; then printf 'ListenPort = %s\n' "$WG_PORT"
    else
      # Standort: den einmal zufällig gewählten Port behalten. Ohne ListenPort bindet syncconf bei jedem Takt
      # einen neuen; die Zentrale schickte dann bis zum nächsten Paket des Standorts an den alten Port, Anfragen
      # der Zentrale (Anrufe an Telefone am Standort) gingen bis zu 10 s verloren.
      lp=$(wg show "$WG_IF" listen-port 2>/dev/null || true)
      case "$lp" in ''|0|*[!0-9]*) ;; *) printf 'ListenPort = %s\n' "$lp" ;; esac
    fi
    printf '\n%s\n' "$1"
  } >"$CONF.tmp") && mv "$CONF.tmp" "$CONF"
  wg syncconf "$WG_IF" "$CONF" || return 1
  # zuletzt gesetzter Schlüssel (unser_if nach einem Neustart)
  pub=$(wg show "$WG_IF" public-key 2>/dev/null) || return 0
  if [ "$pub" != "$(cat "$WG_DATA/if.pub" 2>/dev/null)" ]; then
    printf '%s\n' "$pub" >"$WG_DATA/.if.pub.tmp" && mv "$WG_DATA/.if.pub.tmp" "$WG_DATA/if.pub"
    [ "$(aktiver_schluessel)" = "$WG_DATA/vorlaeufig.key" ] && log "vorläufiger Schlüssel aktiv ($pub)" || log "Schlüssel $pub aktiv"
  fi
}

# Beim Anhalten bleiben telrise-wg und die Tabelle stehen (siehe oben): Der Tunnel überbrückt das Neuerzeugen
beenden() {
  kill "${ABRUF:-}" 2>/dev/null || true
  log "beendet ($WG_IF bleibt)"
  exit 0
}
trap beenden INT TERM

schluessel
# Gehört telrise-wg einem anderen Dienst, nichts daran ändern, auch nicht die Filter (anlegen prüft es noch einmal)
if ip link show "$WG_IF" >/dev/null 2>&1 && ! unser_if && ! rest_ohne_schluessel; then
  log "Abbruch: $WG_IF ist schon belegt (gehört nicht zu diesem Dienst)"
  exit 1
fi
filter

if [ "$ROLLE" = zentrale ]; then
  anlegen "$WG_NETZ.1/24"
  [ -n "$WG_WEB_ZIEL" ] && log "telrise durch den Tunnel: $WG_NETZ.1:$TUNNEL_WEB_PORT -> $WG_WEB_ZIEL" \
    || log "kein Weg zu telrise durch den Tunnel (WG_WEB_ZIEL leer)"
  alt=""; warn_alt=""
  while :; do
    # erst mit telrise-wg: telrise koppelt Standorte nur, wenn der Tunnel der Zentrale steht
    zpub=$(wg pubkey <"$(aktiver_schluessel)" 2>/dev/null) || zpub=""
    if [ -n "$zpub" ] && [ "$zpub" != "$(cat "$WG_DATA/zentrale.pub" 2>/dev/null)" ]; then
      printf '%s\n' "$zpub" >"$WG_DATA/.zentrale.pub.tmp" && mv "$WG_DATA/.zentrale.pub.tmp" "$WG_DATA/zentrale.pub"
    fi
    peers=$(cat "$WG_DATA/peers.conf" 2>/dev/null || true)       # fehlt = keine Peers
    # DNS-Namen der Endpoints auflösen; ein nicht auflösbarer verliert nur seinen Endpoint (syncconf scheiterte sonst ganz)
    if ! printf '%s\n' "$peers" | python3 "$HILFE" aufloesen >"$CONF.peers" 2>"$CONF.warn"; then
      printf '%s\n' "$peers" >"$CONF.peers"; echo "Endpoints nicht aufgelöst" >>"$CONF.warn"
    fi
    warn=$(cat "$CONF.warn")
    if [ "$warn" != "$warn_alt" ]; then [ -n "$warn" ] && log "$warn"; warn_alt=$warn; fi
    if abgleichen "$(cat "$CONF.peers")"; then
      if [ "$peers" != "$alt" ]; then log "Peers übernommen ($(printf '%s\n' "$peers" | grep -c '^\[Peer\]' || true))"; alt=$peers; fi
    else
      log "Peers nicht übernommen (peers.conf fehlerhaft?)"
    fi
    status_schreiben || log "status.json nicht geschrieben"
    if [ "$(vpn_port)" != "$VPN_PORT" ]; then filter && log "VPN der Cisco-Telefone über den Proxy: ${VPN_PORT:-aus}"; fi
    # Geänderte Peers sofort: Beim Umschalten zwischen zwei Servern zählt jede Sekunde
    n=0
    while [ "$n" -lt "$TAKT" ] && [ "$(cat "$WG_DATA/peers.conf" 2>/dev/null || true)" = "$peers" ]; do
      n=$((n + 1))
      sleep 1 &
      wait $! || true
    done
  done
fi

# --- Standort und Rand ---
standort_lesen() {
  # Prüft die Werte, bevor sie in Befehle und die Konfiguration gehen; Ausgabe: wg_ip zentrale_pub zentrale_wg_ip endpunkt
  # (endpunkt „-“: keiner, die Zentrale verbindet)
  python3 "$HILFE" standort "$WG_DATA/standort.json"
}

# Portainer-Stack des Rands (ohne install.sh): Kopplung mit dem Code aus den Stack-Variablen, daneben
if [ "$ROLLE" = rand ] && [ -n "${KOPPEL_CODE:-}" ]; then
  WG_DATA="$WG_DATA" python3 -u "${WG_KOPPELN:-/usr/local/bin/rand_koppeln.py}" &
fi
unset KOPPEL_CODE

log "öffentlicher Schlüssel liegt in $WG_DATA/public.key; warte auf $WG_DATA/standort.json (Kopplung)"
gemeldet=""
until [ -s "$WG_DATA/standort.json" ] && werte=$(standort_lesen 2>&1); do
  if [ -s "$WG_DATA/standort.json" ] && [ "$werte" != "$gemeldet" ]; then log "$werte"; gemeldet=$werte; fi
  sleep 2 & wait $! || true
done
chmod 600 "$WG_DATA/standort.json"
# shellcheck disable=SC2086
set -- $werte
WG_IP=$1
anlegen "$WG_IP/24"
alt=""
while :; do
  if werte=$(standort_lesen 2>&1); then
    # shellcheck disable=SC2086
    set -- $werte
    if [ "$1" != "$WG_IP" ]; then          # neue Tunneladresse nach erneuter Kopplung
      adresse_setzen "$1/24" && WG_IP=$1
      log "Tunneladresse jetzt $WG_IP"
    fi
    if [ "$4" = - ]; then       # Zentrale verbindet: kein Endpoint, fester Port
      peer=$(printf '[Peer]\n# Zentrale\nPublicKey = %s\nAllowedIPs = %s/32\nPersistentKeepalive = 25\n' "$2" "$3")
      lp=fest
    else
      peer=$(printf '[Peer]\n# Zentrale\nPublicKey = %s\nEndpoint = %s\nAllowedIPs = %s/32\nPersistentKeepalive = 25\n' "$2" "$4" "$3")
      lp=""
    fi
    if abgleichen "$peer" "$lp"; then
      if [ "$werte" != "$alt" ]; then
        if [ "$4" = - ]; then log "Zentrale ($3) verbindet sich an UDP $WG_PORT, eigene Adresse $WG_IP"
        else log "Zentrale $4 ($3), eigene Adresse $WG_IP"; fi
        alt=$werte
      fi
    else
      log "Peer Zentrale nicht übernommen (Endpunkt $4 nicht auflösbar?)"
    fi
  else
    log "$werte"
  fi
  # Abruf der Notruf-Daten läuft daneben; stirbt er, startet er beim nächsten Takt neu
  if [ -z "${ABRUF:-}" ] || ! kill -0 "$ABRUF" 2>/dev/null; then
    WG_DATA="$WG_DATA" python3 -u "$ABRUF_SKRIPT" &
    ABRUF=$!
  fi
  sleep "$TAKT" &
  wait $! || true
done
