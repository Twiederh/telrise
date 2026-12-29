#!/bin/sh
# Kamailio für Telrise Softphone: Konfiguration aus der Vorlage, Passwörter der Apps aus telrise, dann starten.
set -eu

# Merkmal vor den Meldungen für fail2ban ("F2B:") und die Rückruf-Kürzel ("XN:"), bei jedem Start neu: Im Protokoll stehen
# auch Texte von Fremden (SDP, User-Agent), über einen Zeilenumbruch ließe sich dort sonst jede Adresse sperren
MERKMAL="M$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')M"

# Standort-Proxy (KAMAILIO_ROLLE=standort, Stack installation/docker-compose.standort.yml): eigene Vorlage
# standort.cfg.template. LAN: Adresse und Präfix der Schnittstelle der Standardroute (ip -4 route get), LAN_IP nur als
# Überschreibung für Rechner mit mehreren Netzen. Tunneladressen aus standort.json (Kopplung, WG_DATA, schreibt T2 bzw.
# die Testanlage). Kein Registrar, keine Kennwörter. Ohne Kopplung, Tunneladresse oder LAN wartet der Proxy; ändern
# sich die Adressen in standort.json oder im LAN, beendet er sich (Docker startet ihn neu). Fehlt die Standardroute
# nur kurz (DHCP), läuft er weiter. Notrufleitung für den Notbetrieb: notruf.json (Abruf) per RPC in die htable notruf,
# bei jeder Änderung neu; das Kennwort steht nur dort im Speicher.
# Rand-Proxy (KAMAILIO_ROLLE=rand, Stack installation/docker-compose.rand.yml): Vorlage rand.cfg.template, Tabellen und
# Füllen über rand_tabellen.py. Draußen: Adresse der Standardroute; öffentliche IPv4 aus der Oberfläche der Zentrale
# (rand/oeffentlich), sonst RAND_OEFFENTLICH; liegt sie nicht auf dem Rechner (NAT davor), bindet Kamailio die lokale und nennt die öffentliche
# (advertise). Tunneladressen aus standort.json, Daten aus WG_DATA/rand/ (Abruf). Tabellen (HA1, Zugänge der Leitungen,
# uac_reg) nur unter /run/kamailio (0600), im Datenordner nur Verweise; alle 20 s neu, nur bei Änderung geladen.
# Ändern sich Adressen, Realm, Gateway-Name oder gibt es nun (k)ein Zertifikat: Ende (Docker startet neu).
if [ "${KAMAILIO_ROLLE:-}" = rand ]; then
  IP_RE='^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}$'
  if [ -n "${RAND_OEFFENTLICH:-}" ]; then
    printf '%s\n' "$RAND_OEFFENTLICH" | grep -Eq "$IP_RE" || { echo "kamailio: RAND_OEFFENTLICH=$RAND_OEFFENTLICH ungültig" >&2; exit 1; }
  fi
  WG_DATA="${WG_DATA:-/data/wg}"
  RD="$WG_DATA/rand"
  # Öffentliche Adresse: aus der Oberfläche der Zentrale (Abruf), sonst RAND_OEFFENTLICH, sonst leer
  oeffentlich() { grep -E "$IP_RE" "$RD/oeffentlich" 2>/dev/null || printf %s "${RAND_OEFFENTLICH:-}"; }
  DATA="${KAMAILIO_DATA:-/data/kamailio}"
  DBDIR="$DATA/db"
  LOG_LEVEL="${KAMAILIO_LOG_LEVEL:-2}"
  RTPENGINE_NG_PORT="${RTPENGINE_NG_PORT:-2223}"
  VORLAGE="${KAMAILIO_VORLAGE:-/usr/local/share/kamailio/rand.cfg.template}"
  HILFE="${RAND_TABELLEN:-/usr/local/bin/rand_tabellen.py}"
  CTL=unix:/run/kamailio/kamailio_ctl
  lokal() { ip -4 -o route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p'; }
  kopplung() {
    python3 - "$WG_DATA/standort.json" <<'PY' 2>/dev/null
import ipaddress, json, sys
try:
    k = json.load(open(sys.argv[1], encoding="utf-8"))
    a, z = (str(ipaddress.IPv4Address(k[f])) for f in ("wg_ip", "zentrale_wg_ip"))
except (OSError, ValueError, KeyError, TypeError):
    sys.exit(1)
print(a, z)
PY
  }
  adresse_da() { ip -4 -o addr show 2>/dev/null | grep -q " inet $1/"; }
  tls_da() { [ -s "$RD/tls/cert.pem" ] && [ -s "$RD/tls/key.pem" ]; }
  # Zustand, bei dessen Änderung neu gestartet wird (ohne Inhalt des Zertifikats: das lädt tls.reload)
  zustand() { echo "$(kopplung || true)|$(lokal)|$(oeffentlich)|$(python3 "$HILFE" namen "$RD")|$(tls_da && echo tls)"; }
  i=0
  until K=$(kopplung) && adresse_da "${K%% *}" && LOKAL=$(lokal) && [ -n "$LOKAL" ]; do
    [ "${1:-}" = check ] || [ "${1:-}" = erzeugen ] && { echo "kamailio: standort.json in $WG_DATA fehlt, Tunneladresse oder Standardroute fehlt" >&2; exit 1; }
    [ $((i % 30)) = 0 ] && echo "kamailio: Rand-Proxy wartet auf die Kopplung ($WG_DATA/standort.json), den Tunnel und die Standardroute"
    i=$((i + 1))
    sleep 2
  done
  WG_IP=${K%% *}
  ZENTRALE=${K##* }
  HINTER_NAT=$(oeffentlich)        # nicht RAND_OEFFENTLICH überschreiben: auf die fällt oeffentlich() zurück
  OEFF=${HINTER_NAT:-$LOKAL}
  # klein: die Vorlage vergleicht Hosts der Route klein geschrieben
  OEFF=$(printf %s "$OEFF" | tr A-Z a-z)
  LOKAL=$(printf %s "$LOKAL" | tr A-Z a-z)
  N=$(python3 "$HILFE" namen "$RD")
  REALM=${N%% *}
  TLS_NAME=${N##* }
  [ "$TLS_NAME" = - ] && TLS_NAME=$OEFF
  TLS_NAME=$(printf %s "$TLS_NAME" | tr A-Z a-z)
  ZUSTAND=$(zustand)
  mkdir -p /run/kamailio "$DBDIR"
  chmod 700 /run/kamailio
  [ -f "$DBDIR/lokal_r" ] || printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int,null)\n' > "$DBDIR/lokal_r"
  # Tabellen aus dem Abruf (0600 unter /run), im Datenordner nur Verweise
  python3 "$HILFE" tabellen "$RD" /run/kamailio /run/kamailio/uacdb "$OEFF" "$LOKAL" >/dev/null
  for t in ha1 num ln lauth dom nb; do ln -sf "/run/kamailio/${t}_r" "$DBDIR/${t}_r"; done
  # Notbetrieb: dispatcher prüft die Zentrale im Tunnel (Satz 1), wie am Standort
  printf '1 sip:%s:5060;transport=tcp 0 0 socket=tcp:%s:5060\n' "$ZENTRALE" "$WG_IP" > /run/kamailio/dispatcher.list
  # Geheimnis für den Prüfwert telrise-a (Teil der App bei einer Haarnadel): einmal erzeugt, bleibt über Neustarts. Kamailio
  # liest es aus geheim_r (nur unter /run, 0600; im Datenordner nur der Verweis), nie aus einer Befehlszeile
  # gültig: genau eine Zeile aus 32 Hexziffern (grep liest die Datei, das Geheimnis steht nie in einer Befehlszeile)
  ra_ok() { [ "$(grep -c '' "$DBDIR/ra_geheim" 2>/dev/null)" = 1 ] && grep -qxE '[0-9a-f]{32}' "$DBDIR/ra_geheim"; }
  if ! ra_ok; then
    (umask 077; od -An -N16 -tx1 /dev/urandom | tr -d ' \n' > "$DBDIR/ra_geheim")
  fi
  # Ohne gültiges Geheimnis nicht starten (sonst trügen Apps kein telrise-a und jede Haarnadel scheiterte still)
  ra_ok || { echo "kamailio: Geheimnis für telrise-a ($DBDIR/ra_geheim) nicht erzeugt" >&2; exit 1; }
  (umask 077; { printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int,null)\nra:0:0:'
                tr -dc 0-9a-f < "$DBDIR/ra_geheim"; printf ':\n'; } > /run/kamailio/geheim_r)
  ln -sf /run/kamailio/geheim_r "$DBDIR/geheim_r"
  TLS=""
  if tls_da; then
    TLS=TLS
    TLSDIR=/run/kamailio/tls
    mkdir -p "$TLSDIR"; chmod 700 "$TLSDIR"
    cp "$RD/tls/cert.pem" "$TLSDIR/cert.pem"; (umask 077; cp "$RD/tls/key.pem" "$TLSDIR/key.pem")
    cat > /run/kamailio/tls.cfg <<TLSCFG
[server:default]
method = TLSv1.2+
verify_certificate = no
require_certificate = no
private_key = $TLSDIR/key.pem
certificate = $TLSDIR/cert.pem

# Gegenstellen draußen (Adressen): wie an der Zentrale ohne Prüfung des Zertifikats
[client:default]
method = TLSv1.2+
verify_certificate = no
require_certificate = no
TLSCFG
  else
    echo "kamailio: kein Zertifikat in $RD/tls - kein TLS 5061 (Apps und Adressen erst mit Zertifikat)"
  fi
  SERVER_ID=$(( $(od -An -N4 -tu4 /dev/urandom) % 2000000000 + 1 ))
  python3 "$HILFE" vorlage "$VORLAGE" /run/kamailio/kamailio.cfg $TLS LOKAL="$LOKAL" OEFF="$OEFF" TLS_NAME="$TLS_NAME" \
    WG_IP="$WG_IP" ZENTRALE="$ZENTRALE" DBDIR="$DBDIR" LOG_LEVEL="$LOG_LEVEL" SERVER_ID="$SERVER_ID" \
    RTPENGINE_NG_PORT="$RTPENGINE_NG_PORT" REALM="$REALM" MERKMAL="$MERKMAL" || exit 1
  # Nur Testanlage: ein privates Netz (a.b.c.0/24) gilt als draußen (Apps, Amt und Gegenstelle im Netz draussen)
  if [ -n "${RAND_TEST_DRAUSSEN:-}" ]; then
    printf '%s\n' "$RAND_TEST_DRAUSSEN" | grep -Eq '^([0-9]{1,3}\.){3}0/24$' || { echo "kamailio: RAND_TEST_DRAUSSEN=$RAND_TEST_DRAUSSEN ungültig" >&2; exit 1; }
    sed -i "1a #!define WITH_TEST_DRAUSSEN\n#!define TEST_DRAUSSEN \"$RAND_TEST_DRAUSSEN\"" /run/kamailio/kamailio.cfg
    echo "kamailio: Testanlage - $RAND_TEST_DRAUSSEN gilt als draußen (RAND_TEST_DRAUSSEN)"
  fi
  echo "kamailio: Rand-Proxy draußen ${OEFF}${HINTER_NAT:+ (lokal $LOKAL)} UDP/TCP 5060${TLS:+, TLS 5061 als $TLS_NAME}, Zentrale ${ZENTRALE} über den Tunnel ${WG_IP}, Realm ${REALM}"
  [ "${1:-}" = check ] && exec kamailio -c -f /run/kamailio/kamailio.cfg
  [ "${1:-}" = erzeugen ] && exit 0

  # fail2ban wie an der Zentrale (route F2B): nie private Netze, die Zentrale im Tunnel und Adressen der Anbieter
  F2BLOG=/run/kamailio/f2b.log
  F2B_ON=0
  if [ "${F2B:-1}" = 1 ] && command -v fail2ban-server >/dev/null; then
    if nft list tables >/dev/null 2>&1; then F2B_ON=1
    else echo "kamailio: fail2ban aus – nftables nicht erlaubt (im Stack cap_add: NET_ADMIN setzen)" >&2; fi
  fi
  if [ "$F2B_ON" = 1 ]; then
    : > "$F2BLOG"
    rm -f /etc/fail2ban/jail.d/*.conf /etc/fail2ban/jail.d/*.local
    ANBIETER=$(python3 "$HILFE" anbieter "$RD" | tr '\n' ' ')
    IGNORE="127.0.0.1/8 ::1 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 ${ZENTRALE} ${ANBIETER} ${F2B_IGNOREIP:-}"
    printf '[Definition]\nfailregex = ^.*F2B: .* von <HOST>$\nignoreregex =\ndatepattern = {NONE}\n' > /etc/fail2ban/filter.d/telrise-sip.conf
    printf '[Definition]\nlogtarget = STDERR\ndbfile = %s/fail2ban.sqlite3\ndbpurgeage = 7d\n' "$DATA" > /etc/fail2ban/fail2ban.local
    cat > /etc/fail2ban/jail.d/telrise-sip.local <<F2BJ
[telrise-sip]
enabled = true
backend = polling
filter = telrise-sip
logpath = $F2BLOG
maxretry = ${F2B_MAXRETRY:-10}
findtime = ${F2B_FINDTIME:-1h}
bantime = ${F2B_BANTIME:-1d}
bantime.increment = true
bantime.maxtime = 4w
ignoreip = $IGNORE
action = nftables[type=multiport, actname=nft-tcp, name=telrise-sip-tcp, port="5060,5061", protocol=tcp]
         nftables[type=multiport, actname=nft-udp, name=telrise-sip-udp, port="5060", protocol=udp]
F2BJ
    # Web-Ports: falsche App-Schlüssel, die telrise der Zentrale sieht (kommen mit dem Abruf)
    . /usr/local/bin/f2b.sh
    f2b_web "$RD/f2b-web.log" "$IGNORE"
    f2b_langsam
    mkdir -p /run/fail2ban
    ok=0
    if fail2ban-client -t >/dev/null 2>&1; then
      fail2ban-server -f -x &
      for i in 1 2 3 4 5 6 7 8 9 10; do
        fail2ban-client ping >/dev/null 2>&1 && { ok=1; break; }
        sleep 1
      done
    fi
    if [ "$ok" = 1 ]; then
      echo "kamailio: fail2ban an – ${F2B_MAXRETRY:-10} Fehlversuche in ${F2B_FINDTIME:-1h} sperren TCP 5060,5061/UDP 5060 für ${F2B_BANTIME:-1d}"
    else
      echo "kamailio: fail2ban startet nicht:" >&2
      fail2ban-client -t >&2 || true
      F2B_ON=0
    fi
  fi
  LOGPIPE=/run/kamailio/log.pipe
  rm -f "$LOGPIPE"
  mkfifo "$LOGPIPE"
  awk -W interactive -v f="$F2BLOG" -v on="$F2B_ON" -v m="$MERKMAL" '{ i = index($0, m); if (i) $0 = substr($0, 1, i - 1) substr($0, i + length(m)); print; fflush() } i && on == 1 && / F2B: / { print strftime("%Y-%m-%d %H:%M:%S") " " $0 >> f; fflush(f) }' < "$LOGPIPE" &
  kamailio -DD -E -f /run/kamailio/kamailio.cfg > "$LOGPIPE" 2>&1 &
  KPID=$!
  ablegen() {
    kamcmd -s "$CTL" htable.store lokal >/dev/null 2>&1 || true
    kamcmd -s "$CTL" db_text.dump >/dev/null 2>&1 || true
  }
  ende() {
    ablegen
    [ "$F2B_ON" = 1 ] && fail2ban-client stop >/dev/null 2>&1 || true
    kill -TERM $KPID 2>/dev/null || true
    wait $KPID || true
    exit "$1"
  }
  trap 'ende 0' TERM INT
  i=0
  until kamcmd -s "$CTL" core.uptime >/dev/null 2>&1 || [ "$i" -ge 30 ]; do sleep 1; i=$((i + 1)); done
  while kill -0 $KPID 2>/dev/null; do
    sleep 20 &
    wait $! || true
    ablegen
    # Tabellen neu (nur geänderte laden); uac_reg mit den Anmeldungen bei den Anbietern
    for t in $(python3 "$HILFE" tabellen "$RD" /run/kamailio /run/kamailio/uacdb "$OEFF" "$LOKAL" || true); do
      if [ "$t" = uacreg ]; then
        kamcmd -s "$CTL" uac.reg_reload >/dev/null 2>&1 && echo "kamailio: Anmeldungen der Leitungen neu geladen" \
          || echo "kamailio: uac.reg_reload gescheitert"
      else
        kamcmd -s "$CTL" htable.reload "$t" >/dev/null 2>&1 || echo "kamailio: htable.reload $t gescheitert"
      fi
    done
    if [ -n "$TLS" ] && tls_da && { ! cmp -s "$RD/tls/cert.pem" "$TLSDIR/cert.pem" || ! cmp -s "$RD/tls/key.pem" "$TLSDIR/key.pem"; }; then
      cp "$RD/tls/cert.pem" "$TLSDIR/cert.pem"; (umask 077; cp "$RD/tls/key.pem" "$TLSDIR/key.pem")
      kamcmd -s "$CTL" tls.reload >/dev/null 2>&1 && echo "kamailio: neues Zertifikat geladen" || echo "kamailio: tls.reload gescheitert"
    fi
    if [ "$(zustand)" != "$ZUSTAND" ]; then
      echo "kamailio: Kopplung, Adresse, Realm, Gateway-Name oder Zertifikat (da/weg) geändert - Neustart"
      ende 1
    fi
    # Zustand für den Abruf (Anmeldungen beim Anbieter, Notbetrieb): meldet standort_abruf.py der Zentrale
    [ -d "${RAND_ZUSTAND_DIR:-/data/zustand}" ] && python3 "$HILFE" zustand "$RD" "${RAND_ZUSTAND_DIR:-/data/zustand}/zustand.json" || true
    [ "$F2B_ON" = 1 ] && [ "$(wc -c < "$F2BLOG")" -gt 1048576 ] && : > "$F2BLOG"
    [ "$F2B_ON" = 1 ] && f2b_web_kuerzen
  done
  wait $KPID || true
  [ "$F2B_ON" = 1 ] && fail2ban-client stop >/dev/null 2>&1 || true
  exit 1
fi
if [ "${KAMAILIO_ROLLE:-}" = standort ]; then
  IP_RE='^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}$'
  if [ -n "${LAN_IP:-}" ]; then
    printf '%s\n' "$LAN_IP" | grep -Eq "$IP_RE" || { echo "kamailio: LAN_IP=$LAN_IP ungültig" >&2; exit 1; }
  fi
  # "<adresse> <präfix>" im LAN: LAN_IP oder Quelladresse der Standardroute, Präfix von der Schnittstelle
  lan() {
    a=${LAN_IP:-$(ip -4 -o route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')}
    [ -n "$a" ] || return 1
    ip -o -4 addr show | awk -v a="$a" '{split($4, x, "/"); if (x[1] == a) {print a, x[2]; f = 1; exit}} END {exit !f}'
  }
  WG_DATA="${WG_DATA:-/data/wg}"
  DATA="${KAMAILIO_DATA:-/data/kamailio}"
  DBDIR="$DATA/db"
  LOG_LEVEL="${KAMAILIO_LOG_LEVEL:-2}"
  RTPENGINE_NG_PORT="${RTPENGINE_NG_PORT:-2223}"
  VORLAGE="${KAMAILIO_VORLAGE:-/usr/local/share/kamailio/standort.cfg.template}"
  CTL=unix:/run/kamailio/kamailio_ctl
  # "<wg_ip> <zentrale_wg_ip>" aus standort.json, nichts bei fehlender oder ungültiger Datei
  kopplung() {
    python3 - "$WG_DATA/standort.json" <<'PY' 2>/dev/null
import ipaddress, json, sys
try:
    k = json.load(open(sys.argv[1], encoding="utf-8"))
    a, z = (str(ipaddress.IPv4Address(k[f])) for f in ("wg_ip", "zentrale_wg_ip"))
except (OSError, ValueError, KeyError, TypeError):
    sys.exit(1)
print(a, z)
PY
  }
  adresse_da() { ip -4 -o addr show 2>/dev/null | grep -q " inet $1/"; }
  i=0
  until K=$(kopplung) && adresse_da "${K%% *}" && L=$(lan); do
    [ "${1:-}" = check ] || [ "${1:-}" = erzeugen ] && { echo "kamailio: standort.json in $WG_DATA fehlt, Tunneladresse fehlt oder LAN nicht ermittelt" >&2; exit 1; }
    [ $((i % 30)) = 0 ] && echo "kamailio: Standort-Proxy wartet auf die Kopplung ($WG_DATA/standort.json), den Tunnel und das LAN${LAN_IP:+ ($LAN_IP)}"
    i=$((i + 1))
    sleep 2
  done
  WG_IP=${K%% *}
  ZENTRALE=${K##* }
  LAN_ADR=${L%% *}
  LAN_NETZ=$(python3 -c 'import ipaddress, sys; print(ipaddress.ip_interface(sys.argv[1]).network)' "$LAN_ADR/${L##* }")
  if [ -n "${LAN_IP:-}" ]; then HERKUNFT="aus LAN_IP"; else HERKUNFT="Schnittstelle der Standardroute"; fi
  mkdir -p /run/kamailio "$DBDIR"
  # expires darf leer sein (Einträge ohne eigene Gültigkeit), sonst schreibt htable.store nichts
  for t in leitung_st lokal_st; do
    [ -f "$DBDIR/$t" ] || printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int,null)\n' > "$DBDIR/$t"
  done
  SERVER_ID=$(( $(od -An -N4 -tu4 /dev/urandom) % 2000000000 + 1 ))
  # Geheimnis für den Prüfwert telrise-nb (Gespräche des Notbetriebs): einmal erzeugt, bleibt über Neustarts
  if ! grep -qE '^[0-9a-f]{32}$' "$DBDIR/nb_geheim" 2>/dev/null; then
    (umask 077; od -An -N16 -tx1 /dev/urandom | tr -d ' \n' > "$DBDIR/nb_geheim")
  fi
  # Kamailio liest es aus der Tabelle geheim_st (db_text, nur unter /run, 0600; im Datenordner nur der Verweis), nie
  # aus einer Befehlszeile oder aus kamailio.cfg
  (umask 077; { printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int,null)\nnb:0:0:'
                tr -dc 0-9a-f < "$DBDIR/nb_geheim"; printf ':\n'; } > /run/kamailio/geheim_st)
  ln -sf /run/kamailio/geheim_st "$DBDIR/geheim_st"
  # Zentrale für dispatcher (Notbetrieb): Satz 1, über den Socket im Tunnel
  printf '1 sip:%s:5060;transport=tcp 0 0 socket=tcp:%s:5060\n' "$ZENTRALE" "$WG_IP" > /run/kamailio/dispatcher.list
  # Notrufleitung: Tabelle nur unter /run (0600), im Datenordner nur der Verweis; leer bis notruf_laden
  rm -f /run/kamailio/notruf.stand
  (umask 077; printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int,null)\n' > /run/kamailio/notruf_st)
  ln -sf /run/kamailio/notruf_st "$DBDIR/notruf_st"
  sed -e "s|\${LAN_IP}|${LAN_ADR}|g" -e "s|\${LAN_NETZ}|${LAN_NETZ}|g" -e "s|\${WG_IP}|${WG_IP}|g" \
      -e "s|\${ZENTRALE}|${ZENTRALE}|g" -e "s|\${DBDIR}|${DBDIR}|g" -e "s|\${LOG_LEVEL}|${LOG_LEVEL}|g" \
      -e "s|\${RTPENGINE_NG_PORT}|${RTPENGINE_NG_PORT}|g" -e "s|\${SERVER_ID}|${SERVER_ID}|g" "$VORLAGE" > /run/kamailio/kamailio.cfg
  if grep -n '\${' /run/kamailio/kamailio.cfg; then
    echo "kamailio: Platzhalter nicht ersetzt (siehe oben)" >&2
    exit 1
  fi
  echo "kamailio: Standort-Proxy im LAN ${LAN_ADR} (UDP/TCP 5060), Netz ${LAN_NETZ} (${HERKUNFT}), Zentrale ${ZENTRALE} über den Tunnel ${WG_IP}"
  [ "${1:-}" = check ] && exec kamailio -c -f /run/kamailio/kamailio.cfg
  [ "${1:-}" = erzeugen ] && exit 0
  kamailio -DD -E -f /run/kamailio/kamailio.cfg &
  KPID=$!
  ablegen() {
    for t in leitung lokal; do kamcmd -s "$CTL" htable.store "$t" >/dev/null 2>&1 || true; done
    kamcmd -s "$CTL" db_text.dump >/dev/null 2>&1 || true      # db_text hält die Tabellen sonst nur im Speicher
  }
  # notruf.json -> /run/kamailio/notruf_st (db_text, 0600) -> htable.reload notruf, nur bei Änderung (Prüfsumme).
  # Kennwort und Benutzer nie im Protokoll und nie in einer Befehlszeile. Ungültige Angaben: kein Notrufweg.
  notruf_laden() {
    python3 - "$WG_DATA/notruf.json" "$CTL" <<'PY' || true
import hashlib, json, os, re, subprocess, sys, time
from pathlib import Path
datei, ctl = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, "/usr/local/bin")
import standort_tabellen
stand, tabelle = Path("/run/kamailio/notruf.stand"), Path("/run/kamailio/notruf_st")
try:
    roh = datei.read_bytes()
except OSError:
    roh = b""
pruefsumme = hashlib.sha256(roh).hexdigest()
if stand.exists() and stand.read_text() == pruefsumme:
    sys.exit(0)
d, werte, grund, nb = {}, {}, "notruf.json ohne Notrufleitung", {}
try:
    d = json.loads(roh) if roh else {}
    n = d.get("notruf")
    if n:
        ziele = {str(k): str(v) for k, v in (n.get("ziele") or {}).items()}
        absender = {str(k): str(v) for k, v in (d.get("absender") or {}).items()}
        werte = {"host": str(n["host"]), "port": str(int(n["port"])), "transport": str(n["transport"]),
                 "benutzer": str(n["benutzer"]), "kennwort": str(n.get("kennwort") or ""),
                 "standard": str(n.get("standard") or "")}
        if n.get("fern") is True:       # direkt beim Anbieter im Internet (Mehrfachanmeldung), nicht im LAN
            werte["fern"], werte["ziel"] = "1", str(n.get("ziel") or "")
        ok = (re.fullmatch(r"[A-Za-z0-9.-]{1,253}", werte["host"]) and werte["transport"] in ("udp", "tcp")
              and 0 < int(werte["port"]) < 65536 and werte["benutzer"]
              and re.fullmatch(r"[A-Za-z0-9.-]{0,253}", werte.get("ziel", ""))
              and not any(c in werte["kennwort"] + werte["benutzer"] for c in "\r\n\0")
              and all(re.fullmatch(r"[0-9*#+]{1,32}", x) for x in [*ziele, *ziele.values()])
              and all(re.fullmatch(r"[0-9]{1,32}", k) and re.fullmatch(r"\+?[0-9]{0,32}", v) for k, v in absender.items())
              and re.fullmatch(r"\+?[0-9]{0,32}", werte["standard"]))
        if not ok:
            werte, grund = {}, "notruf.json mit ungültigen Angaben"
        else:
            werte.update({f"z:{k}": v for k, v in ziele.items()})
            werte.update({f"a:{k}": v for k, v in absender.items()})
except (ValueError, AttributeError, TypeError, KeyError):
    werte, grund = {}, "notruf.json ungültig"
try:
    nb = standort_tabellen.werte(d.get("notbetrieb"))
except Exception as e:      # der Notrufweg darf daran nie scheitern
    print(f"kamailio: Leitungen für den Notbetrieb unbrauchbar ({type(e).__name__})", flush=True)
def esc(t):        # Maskierung von db_text
    return t.replace("\\", "\\\\").replace(":", "\\:").replace("\t", "\\t")
zeilen = ["key_name(str) key_type(int) value_type(int) key_value(str) expires(int,null)"]
# Leeres weglassen: Ein einziger leerer Wert, und db_text lädt die ganze Tabelle nicht („null value not allowed“)
zeilen += [f"{esc(k)}:0:0:{esc(v)}:" for k, v in {**nb, **werte}.items() if v != ""]
neu = tabelle.with_suffix(".neu")
fd = os.open(neu, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.write("\n".join(zeilen) + "\n")
# db_text liest die Datei nur bei neuerer Änderungszeit (Sekunden) neu: sonst bliebe ein Wechsel in derselben Sekunde
# (Anlegen beim Start, gleich danach notruf.json) unbemerkt
try:
    alt = int(tabelle.stat().st_mtime)
except OSError:
    alt = 0
zeit = max(int(time.time()), alt + 1)
os.utime(neu, (zeit, zeit))
os.replace(neu, tabelle)
if subprocess.run(["kamcmd", "-s", ctl, "htable.reload", "notruf"], capture_output=True).returncode != 0:
    print("kamailio: Notrufweg nicht geladen (htable.reload gescheitert), neuer Versuch in 20 s", flush=True)
    sys.exit(0)
stand.write_text(pruefsumme)
if werte:
    ziele = ", ".join(sorted(k[2:] for k in werte if k.startswith("z:")))
    print(f"kamailio: Notrufweg über {werte['host']}:{werte['port']} ({werte['transport']}) geladen, Ziele {ziele}", flush=True)
else:
    print(f"kamailio: kein Notrufweg ({grund})", flush=True)
leitungen = nb.get("ll", "").split(",") if nb.get("ll") else []
print(f"kamailio: Notbetrieb: {len(leitungen)} Leitung(en) vor Ort für Anrufe hinaus und herein", flush=True)
PY
  }
  stop() {
    ablegen
    kill -TERM $KPID 2>/dev/null || true
    wait $KPID || true
    exit 0
  }
  trap stop TERM INT
  i=0
  until kamcmd -s "$CTL" core.uptime >/dev/null 2>&1 || [ "$i" -ge 30 ]; do sleep 1; i=$((i + 1)); done
  notruf_laden
  ROUTE_WEG=0
  while kill -0 $KPID 2>/dev/null; do
    sleep 20 &
    wait $! || true
    ablegen
    notruf_laden
    # Standardroute kurz weg (DHCP-Erneuerung): weiterlaufen, nur eine geänderte Adresse zählt
    NEU_L=$(lan || true)
    if [ -z "$NEU_L" ]; then
      [ "$ROUTE_WEG" = 1 ] || echo "kamailio: Standardroute fehlt - LAN unverändert ${L%% *}, läuft weiter"
      ROUTE_WEG=1
      NEU_L=$L
    else
      ROUTE_WEG=0
    fi
    if [ "$(kopplung || true)" != "$K" ] || [ "$NEU_L" != "$L" ]; then
      echo "kamailio: Kopplung ($WG_DATA/standort.json) oder LAN geändert - Neustart"
      ablegen
      kill -TERM $KPID 2>/dev/null || true
      wait $KPID || true
      exit 1
    fi
  done
  wait $KPID || true
  exit 1
fi

: "${HOST_IP:?HOST_IP = LAN-IP des Docker-Hosts setzen}"
: "${CME_IP:?CME_IP (CME_HOST im Stack) = IP der Anlage setzen}"
# ANLAGE=asterisk: Betrieb ohne CME, CME_IP ist dann die feste IP von Asterisk
ANLAGE="${ANLAGE:-cme}"
case "$ANLAGE" in
  cme) CME_PORT="${CME_PORT:-5060}" ;;
  asterisk) CME_PORT="${CME_PORT:-5080}" ;;
  *) echo "kamailio: ANLAGE=$ANLAGE unbekannt (cme oder asterisk)" >&2; exit 1 ;;
esac
# SIP-Trace (nur ohne CME): HEP an telrise, feste IP .11 im Netz von Asterisk (CME_IP = .10)
if [ "$ANLAGE" = asterisk ]; then TRACE_ZIEL="${TRACE_ZIEL:-${CME_IP%.*}.11:9060}"; else TRACE_ZIEL="127.0.0.1:9"; fi
SIP_DOMAIN="${SIP_DOMAIN:-cme.local}"
# Port der Apps (wie bisher Flexisip) und Port zur CME (Contact des Pools MOB<Nummer>, telrise: B2BUA_PORT)
APP_PORT="${SIP_PORT:-5062}"
CME_SIDE_PORT="${CME_SIDE_PORT:-${B2BUA_PORT:-5064}}"
RPC_PORT="${RPC_PORT:-5069}"
SHARED_LINE_PORT="${SHARED_LINE_PORT:-5074}"
WAIT_PORT="${WAIT_PORT:-5099}"
RELAY_PORT="${RELAY_PORT:-8092}"
RTPENGINE_NG_PORT="${RTPENGINE_NG_PORT:-2223}"
# Medien zu den Apps: SRTP (SDES) – APP_SRTP=0 schaltet auf unverschlüsseltes RTP
if [ "${APP_SRTP:-1}" = "0" ]; then APP_MEDIA="RTP/AVP"; else APP_MEDIA="RTP/SAVP"; fi
# pad-crypto: Cisco-Telefone verwerfen SDES-Schlüssel ohne "=" am Ende
[ "$ANLAGE" = asterisk ] && [ "$APP_MEDIA" = "RTP/SAVP" ] && APP_MEDIA="RTP/SAVP pad-crypto"
# Log: 1 = Fehler/Warnungen, 2 = Info (Standard), 3 = Debug
LOG_LEVEL="${KAMAILIO_LOG_LEVEL:-2}"
DATA="${KAMAILIO_DATA:-/data/kamailio}"
DBDIR="$DATA/db"
PASSWD="${PASSWD_FILE:-/data/push/flexisip-passwd}"
# Zugang von außen (TCP/TLS unter SIP_GW_NAME, Adressen <name>@SIP_PUBLIC_DOMAIN): nur mit Domain und Zertifikat
PUBLIC_DOMAIN="${SIP_PUBLIC_DOMAIN:-}"
EXT_NAME="${SIP_GW_NAME:-}"
EXT_TCP_PORT="${EXT_SIP_PORT:-5060}"
EXT_TLS_PORT="${EXT_TLS_PORT:-5061}"
EXT_UDP_PORT="${EXT_UDP_PORT:-5067}"
EXT_ADV_UDP="${EXT_UDP_PUBLIC_PORT:-5060}"
# Ports, die draußen ankommen (Portweiterleitung am Router), stehen in Via/Record-Route
EXT_ADV_TCP="${EXT_SIP_PUBLIC_PORT:-5060}"
EXT_ADV_TLS="${EXT_TLS_PUBLIC_PORT:-5061}"
CME_EXT_PORT="${CME_EXT_PORT:-5066}"
# Tischtelefone verschlüsselt, nur ohne CME: eigenes Zertifikat (telrise, telefon_tls.py), auch ohne Zugang von außen
TEL_TLS_PORT="${TEL_TLS_PORT:-5063}"
TEL_TLS_QUELLE="${TEL_TLS_CERT_DIR:-/data/push/telefon-tls}"
TEL_TLSDIR=/run/kamailio/telefon-tls
ALIASES="${ALIASES_FILE:-/data/push/sip-aliases}"
# Konferenzen in Jitsi über Jigasi (telrise, Tab Jitsi): CME und Jigasi kommen über diesen Port
CONF_PORT="${CONF_PORT:-5068}"
# Warteraum für Konferenzen (Asterisk, Port im Stack veröffentlicht)
ASTERISK_SIP="${ASTERISK_SIP:-${HOST_IP}:5060}"
CONFERENCES="${CONFERENCES_FILE:-/data/push/conferences}"
VIDEORAEUME="${VIDEORAEUME_FILE:-/data/push/videoraeume}"     # Videokonferenz-Räume (telrise, nur ohne CME)
ACME_JSON="${ACME_JSON:-/data/acme/acme.json}"
TLSDIR=/run/kamailio/tls
VORLAGE="${KAMAILIO_VORLAGE:-/usr/local/share/kamailio/kamailio.cfg.template}"
# Standort-Proxys (telrise: Datei standorte, "<id> <wg_ip>"), nur ohne CME mit STANDORTE=1
STANDORTE_DATEI="${STANDORTE_FILE:-/data/push/standorte}"
# Leitungen nach draußen ohne CME: Kamailio nimmt sie auf HOST_IP:LEITUNG_PORT an (Asterisk nur im Docker-Netz).
# telrise schreibt die Adressen der Leitungen ohne Anmeldung ("<ip> <leitung>", htable lip)
LEITUNG_PORT="${LEITUNG_PORT:-5080}"
LEITUNGEN_DATEI="${LEITUNGEN_FILE:-/data/push/leitungen}"
# Der andere Server bei Redundanz ("<ip> <schlüssel>", 0600, htable partner): Anrufe klingeln auch an seinen Geräten
PARTNER_DATEI="${PARTNER_FILE:-/data/push/partner}"
# Geheimnis für JSON-RPC (schreibt telrise, standort_status.rpc_geheim): ohne die Datei (älteres telrise) gilt wie
# früher nur die Quelle; erscheint oder ändert sie sich, startet Kamailio einmal neu
RPC_GEHEIM_DATEI="${RPC_GEHEIM_FILE:-/data/push/rpc-geheim}"
rpc_geheim() { tr -dc 'A-Za-z0-9_-' < "$RPC_GEHEIM_DATEI" 2>/dev/null | head -c 80; }
RPC_GEHEIM=$(rpc_geheim || true)
# Leitungen vor der CME (nur ANLAGE=cme, telrise Tab Leitungen): Anbieter auf HOST_IP:LEITUNG_PORT (UDP/TCP), zur CME
# über den SIP-Trunk HOST_IP:TRUNK_PORT (UDP, nur von CME_IP). trunk = htable tk, trunk-uacreg = Anmeldungen und
# Kennwörter (0600). Ein nur, wenn eine Leitung eingetragen ist und die öffentliche Adresse bekannt ist.
TRUNK_PORT="${TRUNK_PORT:-5065}"
TRUNK_DATEI="${TRUNK_FILE:-/data/push/trunk}"
TRUNK_UACREG="${TRUNK_UACREG_FILE:-/data/push/trunk-uacreg}"
# Öffentliche Adresse (Contact der Anmeldung, advertise am Port der Leitungen): gleich wie rtpengine
# (rtpengine/entrypoint.sh): fest (SIP_PUBLIC_IP) oder SIP_GW_NAME über einen öffentlichen DNS-Server
public_ip() {
  if [ -n "${SIP_PUBLIC_IP:-}" ]; then echo "$SIP_PUBLIC_IP"; return; fi
  [ -n "${SIP_GW_NAME:-}" ] && [ -n "${SIP_PUBLIC_DOMAIN:-}" ] && command -v dig >/dev/null || return 0
  dig +short +time=3 +tries=2 @"${PUBLIC_DNS:-1.1.1.1}" A "$SIP_GW_NAME" 2>/dev/null \
    | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | head -1 || true
}
TRUNK=0
TRUNK_PUB=""
if [ "$ANLAGE" = cme ] && grep -q '^L' "$TRUNK_DATEI" 2>/dev/null; then
  TRUNK_PUB=$(public_ip)
  if [ -n "$TRUNK_PUB" ]; then
    TRUNK=1
  else
    echo "kamailio: WARNUNG Leitungen eingetragen, aber keine öffentliche Adresse (SIP_PUBLIC_IP oder SIP_GW_NAME) - Leitungen aus" >&2
  fi
fi

# Standorte: Tunnel telrise-wg (Dienst wg) mit ${WG_NETZ}.1. Kamailio hört dort auf TCP 5060 (Geräte und Leitungen hinter
# den Standort-Proxys) und braucht die Adresse schon beim Start: bis WG_WARTEN (30) s warten. Kommt sie nicht, startet
# Kamailio ohne Standorte und beendet sich, sobald sie da ist (Docker startet neu, dann mit Standorten).
STANDORT=0
WG_WARTET=0
WG_NETZ_K=10.99.0
if [ "$ANLAGE" = asterisk ] && [ "${STANDORTE:-}" = 1 ]; then
  WG_NETZ_K="${WG_NETZ:-10.99.0}"
  printf '%s\n' "$WG_NETZ_K" | grep -Eq '^(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){2}$' || {
    echo "kamailio: WG_NETZ=$WG_NETZ_K ungültig: genau drei Stellen 0–255, z. B. 10.99.0" >&2; exit 1; }
fi
WG_IP="$WG_NETZ_K.1"
WG_NETZ_RE=$(printf '%s.' "$WG_NETZ_K" | sed 's/\./\\\\./g')
wg_da() { ip -4 -o addr show 2>/dev/null | grep -q " inet $WG_IP/"; }
if [ "$ANLAGE" = asterisk ] && [ "${STANDORTE:-}" = 1 ]; then
  i=0
  until wg_da || [ "$i" -ge "${WG_WARTEN:-30}" ]; do sleep 1; i=$((i + 1)); done
  if wg_da; then
    STANDORT=1
  else
    WG_WARTET=1
    echo "kamailio: WARNUNG Tunneladresse $WG_IP fehlt (Dienst wg?) - zunächst ohne Standorte" >&2
  fi
fi
# Rand-Proxy (R1): Zeile "R <id>" in der Datei standorte (telrise, Rand gekoppelt) und dazu "<id> <wg_ip>". Nur mit
# Standorten; der Zweig WITH_RAND gilt ab dem Start, kommt oder geht der Rand, startet Kamailio neu (wie WG_WARTET).
# Zwei Rands: "R <erster> <Adresse des aktiven> [<Adresse des anderen> <0|1>]", beide Adressen mit eigener Zeile.
rand_da() {
  z=$(grep -E '^R [0-9]{1,9}( [0-9.]{7,15}( [0-9.]{7,15} [01])?)?$' "$STANDORTE_DATEI" 2>/dev/null | head -n 1)
  [ -n "$z" ] || return 1
  r=$(echo "$z" | cut -d' ' -f2)
  # Adresse so streng wie passwd2htable.py (Oktette 0–255), sonst gälte WITH_RAND ohne htable rand
  o='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
  if [ "$z" = "R $r" ]; then
    grep -Eq "^$r $o(\.$o){3}\$" "$STANDORTE_DATEI" 2>/dev/null
    return
  fi
  for adr in $(echo "$z" | cut -d' ' -f3,4); do
    grep -E "^[0-9]{1,9} $o(\.$o){3}\$" "$STANDORTE_DATEI" | cut -d' ' -f2 | grep -Fxq "$adr" || return 1
  done
}
RAND=0
if [ "$STANDORT" = 1 ] && rand_da; then RAND=1; fi

mkdir -p /run/kamailio "$DBDIR"
# db_text-Tabellen (usrloc, topos) beim ersten Start aus dem Paket
SCHEMA=/usr/share/kamailio/dbtext/kamailio
if [ -d "$SCHEMA" ]; then
  for t in version location location_attrs topos_d topos_t; do
    [ -f "$DBDIR/$t" ] || { [ -f "$SCHEMA/$t" ] && cp "$SCHEMA/$t" "$DBDIR/$t"; } || true
  done
fi
# topos lässt Spalten leer (z.B. x_context) – db_text lehnt die Zeile sonst ab ("null value not allowed"),
# der Anruf kommt dann nicht zur App. Alle Spalten außer id dürfen leer sein (auch für vorhandene Tabellen).
for t in topos_d topos_t; do
  [ -f "$DBDIR/$t" ] && sed -i '1s/(\(string\|int\))/(\1,null)/g' "$DBDIR/$t"
done
USRLOC_DB_MODE=0
[ -f "$DBDIR/location" ] && [ -f "$DBDIR/version" ] && USRLOC_DB_MODE=1

# Passwörter: ohne gültige Datei leere Tabellen (keine App kommt durch, Kamailio läuft trotzdem)
if ! python3 /usr/local/bin/passwd2htable.py "$PASSWD" "$DBDIR" >/dev/null; then
  echo "kamailio: $PASSWD fehlt oder ist ungültig - noch keine App-Passwörter"
  for t in subs_ha1 subs_num; do
    [ -f "$DBDIR/$t" ] || printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int)\n' > "$DBDIR/$t"
  done
fi

python3 /usr/local/bin/passwd2htable.py --aliases "$ALIASES" "$DBDIR" >/dev/null || true
python3 /usr/local/bin/passwd2htable.py --conf "$CONFERENCES" "$DBDIR" >/dev/null || true
python3 /usr/local/bin/passwd2htable.py --video "$VIDEORAEUME" "$DBDIR" >/dev/null || true
# Anmeldungen der Leitungen (htable lr, dbmode=1): bleiben über Neustarts; expires darf leer sein, sonst schreibt
# htable.store nichts
[ "$ANLAGE" = asterisk ] && [ ! -f "$DBDIR/leitung_lr" ] && printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int,null)\n' > "$DBDIR/leitung_lr" || true
python3 /usr/local/bin/passwd2htable.py --leitungen "$LEITUNGEN_DATEI" "$DBDIR" >/dev/null || \
  { [ -f "$DBDIR/leitung_ip" ] || printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int)\n' > "$DBDIR/leitung_ip"; }
python3 /usr/local/bin/passwd2htable.py --partner "$PARTNER_DATEI" "$DBDIR" >/dev/null || \
  printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int)\n' > "$DBDIR/partner"
python3 /usr/local/bin/passwd2htable.py --standorte "$STANDORTE_DATEI" "$DBDIR" >/dev/null || \
  { [ -f "$DBDIR/standort_wg" ] || printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int)\n' > "$DBDIR/standort_wg"; }
# Leitungen vor der CME: Tabellen trunk (tk), trunk_auth (tka) und uacreg (uac_reg) immer anlegen
if [ "$TRUNK" = 1 ]; then
  python3 /usr/local/bin/passwd2htable.py --trunk "$TRUNK_DATEI" "$DBDIR" >/dev/null || true
  python3 /usr/local/bin/passwd2htable.py --uacreg "$TRUNK_UACREG" "$DBDIR" "$HOST_IP" >/dev/null || true
fi
# Rückruf-Kürzel für Anrufer draußen (htable xn): "XN:"-Zeilen aus dem Protokoll (siehe unten), 90 Tage
CALLBACKS="$DATA/callbacks"
python3 /usr/local/bin/passwd2htable.py --callbacks "$CALLBACKS" "$DBDIR" >/dev/null || \
  { [ -f "$DBDIR/ext_callback" ] || printf 'key_name(str) key_type(int) value_type(int) key_value(str) expires(int)\n' > "$DBDIR/ext_callback"; }

# Zertifikat: eigene Dateien in TLS_CERT_DIR (cert.pem, key.pem; Standard: von telrise per Let's Encrypt im Volume
# softphone-data) oder aus der acme.json von Traefik
TLS_CERT_DIR="${TLS_CERT_DIR:-/data/push/tls}"
cert_update() {
  if [ -n "${TLS_CERT_DIR:-}" ] && [ -f "$TLS_CERT_DIR/cert.pem" ] && [ -f "$TLS_CERT_DIR/key.pem" ]; then
    mkdir -p "$TLSDIR"
    if ! cmp -s "$TLS_CERT_DIR/cert.pem" "$TLSDIR/cert.pem" || ! cmp -s "$TLS_CERT_DIR/key.pem" "$TLSDIR/key.pem"; then
      cp "$TLS_CERT_DIR/cert.pem" "$TLSDIR/cert.pem"; (umask 077; cp "$TLS_CERT_DIR/key.pem" "$TLSDIR/key.pem")
      chmod 600 "$TLSDIR/key.pem"; echo changed
    else
      echo unchanged
    fi
  else
    python3 /usr/local/bin/acme2pem.py "$ACME_JSON" "$EXT_NAME" "$TLSDIR"
  fi
}
EXT=0
if [ -n "$PUBLIC_DOMAIN" ] && [ -n "$EXT_NAME" ]; then
  if cert_update >/dev/null; then
    EXT=1
  else
    echo "kamailio: kein Zertifikat für $EXT_NAME (ACME_JSON $ACME_JSON bzw. TLS_CERT_DIR) - kein Zugang von außen"
  fi
fi
# Zertifikat für die Tischtelefone übernehmen. Fehlt es noch (telrise schreibt es beim ersten Start), tut es ein
# vorläufiges, damit der Port da ist; die Telefone nehmen nur das echte an.
tel_cert_update() {
  if [ -f "$TEL_TLS_QUELLE/cert.pem" ] && [ -f "$TEL_TLS_QUELLE/key.pem" ]; then
    if ! cmp -s "$TEL_TLS_QUELLE/cert.pem" "$TEL_TLSDIR/cert.pem" || ! cmp -s "$TEL_TLS_QUELLE/key.pem" "$TEL_TLSDIR/key.pem"; then
      ( umask 077; cp "$TEL_TLS_QUELLE/key.pem" "$TEL_TLSDIR/key.pem"; cp "$TEL_TLS_QUELLE/cert.pem" "$TEL_TLSDIR/cert.pem" ) && echo changed
    fi
  elif [ ! -f "$TEL_TLSDIR/cert.pem" ]; then
    ( umask 077; openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=vorlaeufig" \
        -keyout "$TEL_TLSDIR/key.pem" -out "$TEL_TLSDIR/cert.pem" ) >/dev/null 2>&1
  fi
}
STD_TLSDIR="$TLSDIR"
if [ "$ANLAGE" = asterisk ]; then
  mkdir -p "$TEL_TLSDIR"
  tel_cert_update >/dev/null || echo "kamailio: Zertifikat für die Tischtelefone fehlt" >&2
  [ "$EXT" = 1 ] || STD_TLSDIR="$TEL_TLSDIR"
fi
cat > /run/kamailio/tls.cfg <<TLS
[server:default]
method = TLSv1.2+
verify_certificate = no
require_certificate = no
private_key = $STD_TLSDIR/key.pem
certificate = $STD_TLSDIR/cert.pem

[client:default]
method = TLSv1.2+
verify_certificate = no
require_certificate = no
TLS
[ "$ANLAGE" = asterisk ] && cat >> /run/kamailio/tls.cfg <<TLS

[server:$HOST_IP:$TEL_TLS_PORT]
method = TLSv1.2+
verify_certificate = no
require_certificate = no
private_key = $TEL_TLSDIR/key.pem
certificate = $TEL_TLSDIR/cert.pem
TLS

HOST_IP_RE=$(printf '%s' "$HOST_IP" | sed 's/\./\\\\./g')
# Domains klein (Kamailio vergleicht mit $(rd{s.tolower}), sonst sperrte „nur“ die eigene Domain bei SIP_PUBLIC_DOMAIN
# mit Großbuchstaben). Das Zertifikat sucht cert_update weiter unter dem Namen wie gesetzt. SIP_DOMAIN bleibt: Sie ist
# der Realm des Digest, telrise rechnet die HA1 mit dem Wert wie gesetzt.
PUBLIC_DOMAIN_K=$(printf '%s' "$PUBLIC_DOMAIN" | tr 'A-Z' 'a-z')
EXT_NAME_K=$(printf '%s' "$EXT_NAME" | tr 'A-Z' 'a-z')
case "$SIP_DOMAIN" in
  *[A-Z]*) echo "kamailio: WARNUNG SIP_DOMAIN=$SIP_DOMAIN mit Großbuchstaben - Adressen und Domain-Regel vergleichen klein" >&2 ;;
esac
sed -e "s|\${HOST_IP}|${HOST_IP}|g" -e "s|\${HOST_IP_RE}|${HOST_IP_RE}|g" -e "s|\${CME_IP}|${CME_IP}|g" \
    -e "s|\${CME_PORT}|${CME_PORT}|g" -e "s|\${SIP_DOMAIN}|${SIP_DOMAIN}|g" -e "s|\${APP_PORT}|${APP_PORT}|g" \
    -e "s|\${CME_SIDE_PORT}|${CME_SIDE_PORT}|g" -e "s|\${RPC_PORT}|${RPC_PORT}|g" -e "s|\${WAIT_PORT}|${WAIT_PORT}|g" \
    -e "s|\${RELAY_PORT}|${RELAY_PORT}|g" -e "s|\${SHARED_LINE_PORT}|${SHARED_LINE_PORT}|g" -e "s|\${RTPENGINE_NG_PORT}|${RTPENGINE_NG_PORT}|g" \
    -e "s|\${APP_MEDIA}|${APP_MEDIA}|g" -e "s|\${LOG_LEVEL}|${LOG_LEVEL}|g" -e "s|\${DBDIR}|${DBDIR}|g" \
    -e "s|\${USRLOC_DB_MODE}|${USRLOC_DB_MODE}|g" -e "s|\${PUBLIC_DOMAIN}|${PUBLIC_DOMAIN_K:-invalid}|g" \
    -e "s|\${EXT_NAME}|${EXT_NAME_K:-invalid}|g" -e "s|\${EXT_TCP_PORT}|${EXT_TCP_PORT}|g" -e "s|\${EXT_TLS_PORT}|${EXT_TLS_PORT}|g" \
    -e "s|\${EXT_ADV_TCP}|${EXT_ADV_TCP}|g" -e "s|\${EXT_ADV_TLS}|${EXT_ADV_TLS}|g" -e "s|\${CME_EXT_PORT}|${CME_EXT_PORT}|g" \
    -e "s|\${EXT_UDP_PORT}|${EXT_UDP_PORT}|g" -e "s|\${EXT_ADV_UDP}|${EXT_ADV_UDP}|g" -e "s|\${CONF_PORT}|${CONF_PORT}|g" -e "s|\${ASTERISK_SIP}|${ASTERISK_SIP}|g" \
    -e "s|\${WG_IP}|${WG_IP}|g" -e "s|\${WG_NETZ_RE}|${WG_NETZ_RE}|g" -e "s|\${LEITUNG_PORT}|${LEITUNG_PORT}|g" \
    -e "s|\${TEL_TLS_PORT}|${TEL_TLS_PORT}|g" -e "s|\${TRACE_ZIEL}|${TRACE_ZIEL}|g" -e "s|\${TRUNK_PORT}|${TRUNK_PORT}|g" -e "s|\${TRUNK_PUB}|${TRUNK_PUB:-invalid}|g" \
    -e "s|\${MERKMAL}|${MERKMAL}|g" -e "s|\${RPC_GEHEIM}|${RPC_GEHEIM:-invalid}|g" "$VORLAGE" > /run/kamailio/kamailio.cfg
chmod 600 /run/kamailio/kamailio.cfg
[ -n "$RPC_GEHEIM" ] && sed -i '1a #!define WITH_RPC_GEHEIM' /run/kamailio/kamailio.cfg
# Zugang von außen einschalten (Präprozessor: #!ifdef WITH_EXT)
[ "$EXT" = 1 ] && sed -i '1a #!define WITH_EXT' /run/kamailio/kamailio.cfg
[ "$ANLAGE" = asterisk ] && sed -i '1a #!define WITH_ASTERISK' /run/kamailio/kamailio.cfg
# Ohne CME: server_id bei jedem Start neu. rtpengine erkennt Befehle am Cookie "<server_id>_<pid>_<Zähler>" als
# Wiederholung; nach einem Neustart im Container wiederholen sich pid und Zähler, rtpengine gab sonst die gespeicherte
# Antwort eines alten Befehls zurück (Gespräch ohne Ton). Mit CME bleibt die Datei unverändert.
[ "$ANLAGE" = asterisk ] && sed -i "1a server_id=$(( $(od -An -N4 -tu4 /dev/urandom) % 2000000000 + 1 ))" /run/kamailio/kamailio.cfg
# Standorte (Präprozessor: #!ifdef WITH_STANDORTE, nur zusammen mit WITH_ASTERISK) und Socket im Tunnel
[ "$STANDORT" = 1 ] && sed -i -e '1a #!define WITH_STANDORTE' -e "1a listen=tcp:${WG_IP}:5060" /run/kamailio/kamailio.cfg
# Rand-Proxy (Präprozessor: #!ifdef WITH_RAND, nur zusammen mit WITH_STANDORTE)
[ "$RAND" = 1 ] && sed -i '1a #!define WITH_RAND' /run/kamailio/kamailio.cfg
# Leitungen vor der CME (Präprozessor: #!ifdef WITH_TRUNK): Anbieter mit öffentlicher Adresse im Via/Record-Route,
# Trunk zur CME nur im LAN
[ "$TRUNK" = 1 ] && sed -i -e '1a #!define WITH_TRUNK' \
  -e "1a listen=udp:${HOST_IP}:${LEITUNG_PORT} advertise ${TRUNK_PUB}:${LEITUNG_PORT}" \
  -e "1a listen=tcp:${HOST_IP}:${LEITUNG_PORT} advertise ${TRUNK_PUB}:${LEITUNG_PORT}" \
  -e "1a listen=udp:${HOST_IP}:${TRUNK_PORT}" /run/kamailio/kamailio.cfg
# Mit Leitungen auch mit CME server_id je Start neu (siehe oben): Kamailio startet beim Ein-/Ausschalten der Leitungen
# von selbst neu, rtpengine hielt "answer" danach für die Wiederholung eines alten Befehls (Ablauf TK4)
[ "$TRUNK" = 1 ] && [ "$ANLAGE" != asterisk ] && \
  sed -i "1a server_id=$(( $(od -An -N4 -tu4 /dev/urandom) % 2000000000 + 1 ))" /run/kamailio/kamailio.cfg
if grep -n '\${' /run/kamailio/kamailio.cfg; then
  echo "kamailio: Platzhalter nicht ersetzt (siehe oben)" >&2
  exit 1
fi
[ "$EXT" = 1 ] && echo "kamailio: von außen ${EXT_NAME} TCP ${EXT_TCP_PORT}/TLS ${EXT_TLS_PORT}/UDP ${EXT_UDP_PORT} (hier ${HOST_IP}), Adressen @${PUBLIC_DOMAIN}, zur CME über ${HOST_IP}:${CME_EXT_PORT}"
[ "$STANDORT" = 1 ] && echo "kamailio: Standorte über den Tunnel ${WG_IP} TCP 5060"
[ "$RAND" = 1 ] && echo "kamailio: Rand-Proxy gekoppelt (Apps, Leitungen und Adressen über den Tunnel)"
[ "$TRUNK" = 1 ] && echo "kamailio: Leitungen vor der CME: Anbieter ${HOST_IP}:${LEITUNG_PORT} (draußen ${TRUNK_PUB}), Trunk zur CME über ${HOST_IP}:${TRUNK_PORT}"
echo "kamailio: Apps ${HOST_IP}:${APP_PORT}, CME ${CME_IP}:${CME_PORT} über ${HOST_IP}:${CME_SIDE_PORT}, Konferenzen (Jitsi) über ${HOST_IP}:${CONF_PORT}, Medien zu den Apps: ${APP_MEDIA%% *}, Anmeldungen ${USRLOC_DB_MODE:+gespeichert (db_mode $USRLOC_DB_MODE)}"

# Privater Speicher je Prozess (pkg): Der Standard von 8 MB reicht ohne CME kaum noch für die Konfiguration (mit
# WITH_EXT und WITH_STANDORTE scheiterte das Einlesen schon bei 7 MB, mit WITH_RAND bei 8 MB). Mit CME unverändert.
PKG_M=""
PKG_MB="${KAMAILIO_PKG_MB:-32}"
case "$PKG_MB" in ''|*[!0-9]*) echo "kamailio: KAMAILIO_PKG_MB=$PKG_MB ungültig, nehme 32" >&2; PKG_MB=32 ;; esac
[ "$ANLAGE" = asterisk ] && PKG_M="-M $PKG_MB"
# Gemeinsamer Speicher (shm): Der Standard von 64 MB war mit 3000 BLF-Abos voll, Kamailio stürzte ab (tests/last). Belegt
# wird nur, was gebraucht wird. Mit CME unverändert.
SHM_MB="${KAMAILIO_SHM_MB:-512}"
case "$SHM_MB" in ''|*[!0-9]*) echo "kamailio: KAMAILIO_SHM_MB=$SHM_MB ungültig, nehme 512" >&2; SHM_MB=512 ;; esac
[ "$ANLAGE" = asterisk ] && PKG_M="$PKG_M -m $SHM_MB"
[ "${1:-}" = "check" ] && exec kamailio -c $PKG_M -f /run/kamailio/kamailio.cfg
# nur die Datei erzeugen (tests/test_kamailio_cfg.py)
[ "${1:-}" = "erzeugen" ] && exit 0

# Ohne CME gehört Port LEITUNG_PORT jetzt Kamailio (früher veröffentlichte Asterisk ihn). Läuft beim Update noch der
# alte Asterisk-Container, ist er kurz belegt: bis 30 s warten, dann beenden (Docker startet neu)
leitung_port_frei() {
  python3 - "$HOST_IP" "$LEITUNG_PORT" <<'PORTPY'
import socket, sys
for art in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, art)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((sys.argv[1], int(sys.argv[2])))
    except OSError:
        sys.exit(1)
    finally:
        s.close()
PORTPY
}
if [ "$ANLAGE" = asterisk ]; then
  frei=0
  for i in $(seq 1 30); do
    leitung_port_frei && { frei=1; break; }
    [ "$i" = 1 ] && echo "kamailio: Port ${LEITUNG_PORT} noch belegt (alter Asterisk?) - warte bis 30 s" >&2
    sleep 1
  done
  if [ "$frei" != 1 ]; then
    echo "kamailio: Port ${LEITUNG_PORT} noch belegt (alter Asterisk?) - Abbruch" >&2
    exit 1
  fi
fi

# fail2ban: Fehlversuche aus dem Internet (Kamailio-Zeilen "F2B: … von <IP>", route F2B) – nach F2B_MAXRETRY
# Versuchen in F2B_FINDTIME wird die Adresse für F2B_BANTIME an den Ports von draußen gesperrt (nftables, eigene
# Tabelle). Braucht cap_add NET_ADMIN; F2B=0 schaltet ab. Sperren stehen in $DATA/fail2ban.sqlite3.
F2BLOG=/run/kamailio/f2b.log
F2B_ON=0
if [ "$EXT" = 1 ] && [ "${F2B:-1}" = 1 ] && command -v fail2ban-server >/dev/null; then
  if nft list tables >/dev/null 2>&1; then
    F2B_ON=1
  else
    echo "kamailio: fail2ban aus – nftables nicht erlaubt (im Stack cap_add: NET_ADMIN setzen)" >&2
  fi
fi
F2B_TCP="${EXT_TCP_PORT},${EXT_TLS_PORT}"
F2B_UDP="${EXT_UDP_PORT}"
# ohne CME kommen auch die Leitungen von draußen (Anrufe mit unbekanntem Kürzel: route VON_LEITUNG)
[ "$ANLAGE" = asterisk ] && F2B_TCP="${F2B_TCP},${LEITUNG_PORT}" && F2B_UDP="${F2B_UDP},${LEITUNG_PORT}"
# mit CME und Leitungen vor der CME ebenso (route TRUNK_VON_ANBIETER)
[ "$TRUNK" = 1 ] && F2B_TCP="${F2B_TCP},${LEITUNG_PORT}" && F2B_UDP="${F2B_UDP},${LEITUNG_PORT}"
if [ "$F2B_ON" = 1 ]; then
  : > "$F2BLOG"
  rm -f /etc/fail2ban/jail.d/*.conf /etc/fail2ban/jail.d/*.local
  IGNORE="127.0.0.1/8 ::1 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 ${HOST_IP} ${SIP_PUBLIC_IP:-} ${F2B_IGNOREIP:-}"
  # Tunnel der Standorte nie sperren (sonst sperrt ein falsch eingestelltes Telefon den ganzen Standort)
  [ "$STANDORT" = 1 ] && IGNORE="$IGNORE ${WG_NETZ_K}.0/24"
  cat > /etc/fail2ban/filter.d/telrise-sip.conf <<'F2BF'
[Definition]
failregex = ^.*F2B: .* von <HOST>$
ignoreregex =
datepattern = {NONE}
F2BF
  cat > /etc/fail2ban/fail2ban.local <<F2BS
[Definition]
logtarget = STDERR
dbfile = $DATA/fail2ban.sqlite3
dbpurgeage = 7d
F2BS
  cat > /etc/fail2ban/jail.d/telrise-sip.local <<F2BJ
[telrise-sip]
enabled = true
backend = polling
filter = telrise-sip
logpath = $F2BLOG
maxretry = ${F2B_MAXRETRY:-10}
findtime = ${F2B_FINDTIME:-1h}
bantime = ${F2B_BANTIME:-1d}
bantime.increment = true
bantime.maxtime = 4w
ignoreip = $IGNORE
action = nftables[type=multiport, actname=nft-tcp, name=telrise-sip-tcp, port="${F2B_TCP}", protocol=tcp]
         nftables[type=multiport, actname=nft-udp, name=telrise-sip-udp, port="${F2B_UDP}", protocol=udp]
F2BJ
  # ohne CME auch die Web-Ports (Traefik): telrise meldet falsche App-Schlüssel und Anmeldungen. Mit CME sieht
  # telrise nur die Adresse des Proxys davor, dort geht das nicht.
  if [ "$ANLAGE" = asterisk ]; then
    . /usr/local/bin/f2b.sh
    f2b_web /data/push/f2b-web.log "$IGNORE"
    f2b_langsam
  fi
  mkdir -p /run/fail2ban
  ok=0
  if fail2ban-client -t >/dev/null 2>&1; then
    fail2ban-server -f -x &
    for i in 1 2 3 4 5 6 7 8 9 10; do
      fail2ban-client ping >/dev/null 2>&1 && { ok=1; break; }
      sleep 1
    done
  fi
  if [ "$ok" = 1 ]; then
    echo "kamailio: fail2ban an – ${F2B_MAXRETRY:-10} Fehlversuche in ${F2B_FINDTIME:-1h} sperren TCP ${F2B_TCP}/UDP ${F2B_UDP} für ${F2B_BANTIME:-1d}"
  else
    echo "kamailio: fail2ban startet nicht:" >&2
    fail2ban-client -t >&2 || true
    F2B_ON=0
  fi
fi

# Ausgabe von Kamailio: unverändert ins Log des Containers, Zeilen "F2B:" zusätzlich in $F2BLOG für fail2ban,
# Zeilen "XN:" (neue Rückruf-Kürzel) in $CALLBACKS. Beides nur mit $MERKMAL davor (siehe oben), das hier wegfällt
LOGPIPE=/run/kamailio/log.pipe
rm -f "$LOGPIPE"
mkfifo "$LOGPIPE"
awk -W interactive -v f="$F2BLOG" -v on="$F2B_ON" -v cb="$CALLBACKS" -v m="$MERKMAL" \
  '{ i = index($0, m); if (i) $0 = substr($0, 1, i - 1) substr($0, i + length(m)); print; fflush() } i && on == 1 && / F2B: / { print strftime("%Y-%m-%d %H:%M:%S") " " $0 >> f; fflush(f) } i && / XN: / { print >> cb; fflush(cb) }' < "$LOGPIPE" &
kamailio -DD -E $PKG_M -f /run/kamailio/kamailio.cfg > "$LOGPIPE" 2>&1 &
KPID=$!
# Anmeldungen (usrloc) und topos auf die Platte: db_text schreibt Änderungen sonst nicht von selbst zurück, nach
# einem Neustart fehlten Apps und bekamen auch keinen Push mehr
db_dump() {
  [ "$ANLAGE" = asterisk ] && { kamcmd -s unix:/run/kamailio/kamailio_ctl htable.store lr >/dev/null 2>&1 || true; }
  kamcmd -s unix:/run/kamailio/kamailio_ctl db_text.dump >/dev/null 2>&1 || true
}
stop() {
  # Zuerst sichern: Docker beendet den Container sonst womöglich hart, bevor die Anmeldungen auf der Platte sind
  db_dump
  # Wird die ganze Anlage neu gestartet, legt Asterisk vorher alle Gespräche auf: diese BYE noch zustellen
  [ "$ANLAGE" = asterisk ] && sleep 4
  db_dump
  kill -TERM $KPID 2>/dev/null || true
  wait $KPID || true
  [ "$F2B_ON" = 1 ] && fail2ban-client stop >/dev/null 2>&1 || true
  exit 0
}
trap stop TERM INT

# Neue Passwörter von telrise übernehmen (alle 20 s), dann die htables neu laden
while kill -0 $KPID 2>/dev/null; do
  sleep 20 &
  wait $! || true
  db_dump
  if out=$(python3 /usr/local/bin/passwd2htable.py "$PASSWD" "$DBDIR" 2>/dev/null) && [ "$out" = "changed" ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload ha1 >/dev/null 2>&1 || true
    kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload num >/dev/null 2>&1 || true
    echo "kamailio: App-Passwörter aktualisiert"
  fi
  if out=$(python3 /usr/local/bin/passwd2htable.py --aliases "$ALIASES" "$DBDIR" 2>/dev/null) && [ "$out" = "changed" ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload alias >/dev/null 2>&1 || true
    echo "kamailio: Adressen für Anrufe von draußen aktualisiert"
  fi
  if out=$(python3 /usr/local/bin/passwd2htable.py --conf "$CONFERENCES" "$DBDIR" 2>/dev/null) && [ "$out" = "changed" ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload conf >/dev/null 2>&1 || true
    echo "kamailio: Konferenzräume (Jitsi) aktualisiert"
  fi
  if [ "${ANLAGE:-cme}" = asterisk ] && out=$(python3 /usr/local/bin/passwd2htable.py --video "$VIDEORAEUME" "$DBDIR" 2>/dev/null) && [ "$out" = "changed" ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload vk >/dev/null 2>&1 || true
    echo "kamailio: Videokonferenz-Räume aktualisiert"
  fi
  if out=$(python3 /usr/local/bin/passwd2htable.py --leitungen "$LEITUNGEN_DATEI" "$DBDIR" 2>/dev/null) && [ "$out" = "changed" ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload lip >/dev/null 2>&1 || true
    echo "kamailio: Adressen der Leitungen ohne Anmeldung aktualisiert"
  fi
  if [ "$ANLAGE" = asterisk ] && out=$(python3 /usr/local/bin/passwd2htable.py --partner "$PARTNER_DATEI" "$DBDIR" 2>/dev/null) && [ "$out" = "changed" ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload partner >/dev/null 2>&1 || true
    echo "kamailio: anderer Server (Redundanz) aktualisiert"
  fi
  if out=$(python3 /usr/local/bin/passwd2htable.py --standorte "$STANDORTE_DATEI" "$DBDIR" 2>/dev/null) && [ "$out" = "changed" ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload standort >/dev/null 2>&1 || true
    echo "kamailio: Standorte aktualisiert"
  fi
  # Rand-Proxy gekoppelt oder entkoppelt: neu starten (Docker), der Zweig WITH_RAND gilt nur ab dem Start
  if [ "$STANDORT" = 1 ]; then
    if rand_da; then r_jetzt=1; else r_jetzt=0; fi
    if [ "$r_jetzt" != "$RAND" ]; then
      echo "kamailio: Rand-Proxy $( [ "$r_jetzt" = 1 ] && echo gekoppelt || echo entkoppelt ) - Neustart"
      db_dump
      kill -TERM $KPID 2>/dev/null || true
      wait $KPID || true
      [ "$F2B_ON" = 1 ] && fail2ban-client stop >/dev/null 2>&1 || true
      exit 1
    fi
  fi
  # Leitungen vor der CME: Tabellen neu laden; Anmeldungen per uac.reg_reload
  if [ "$TRUNK" = 1 ]; then
    if out=$(python3 /usr/local/bin/passwd2htable.py --trunk "$TRUNK_DATEI" "$DBDIR" 2>/dev/null) && [ "$out" = "changed" ]; then
      kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload tk >/dev/null 2>&1 || true
      echo "kamailio: Leitungen vor der CME aktualisiert"
    fi
    if out=$(python3 /usr/local/bin/passwd2htable.py --uacreg "$TRUNK_UACREG" "$DBDIR" "$HOST_IP" 2>/dev/null) && [ "$out" = "changed" ]; then
      kamcmd -s unix:/run/kamailio/kamailio_ctl htable.reload tka >/dev/null 2>&1 || true
      kamcmd -s unix:/run/kamailio/kamailio_ctl uac.reg_reload >/dev/null 2>&1 || true
      echo "kamailio: Anmeldungen der Leitungen aktualisiert"
    fi
  fi
  if [ "$(rpc_geheim || true)" != "$RPC_GEHEIM" ]; then
    echo "kamailio: Geheimnis für JSON-RPC ist da oder geändert - Neustart"
    db_dump
    kill -TERM $KPID 2>/dev/null || true
    wait $KPID || true
    [ "$F2B_ON" = 1 ] && fail2ban-client stop >/dev/null 2>&1 || true
    exit 1
  fi
  # Erste Leitung eingetragen, alle weg oder neue öffentliche Adresse: neu starten (Docker), Ports und Contact neu
  if [ "$ANLAGE" = cme ]; then
    T_NEU=0
    grep -q '^L' "$TRUNK_DATEI" 2>/dev/null && T_NEU=1
    if [ "$T_NEU" = 1 ] && [ "$TRUNK" = 1 ] && [ -z "${SIP_PUBLIC_IP:-}" ]; then
      P_NEU=$(public_ip)
      [ -n "$P_NEU" ] && [ "$P_NEU" != "$TRUNK_PUB" ] && T_NEU=2
    fi
    if [ "$T_NEU" = 2 ] || { [ "$T_NEU" = 1 ] && [ "$TRUNK" = 0 ] && [ -n "$(public_ip)" ]; } || { [ "$T_NEU" = 0 ] && [ "$TRUNK" = 1 ]; }; then
      echo "kamailio: Leitungen vor der CME geändert (ein/aus oder öffentliche Adresse) - Neustart"
      db_dump
      kill -TERM $KPID 2>/dev/null || true
      wait $KPID || true
      [ "$F2B_ON" = 1 ] && fail2ban-client stop >/dev/null 2>&1 || true
      exit 1
    fi
  fi
  # Tunneladresse kam erst nach dem Start: neu starten (Docker), dann mit Standorten
  if [ "$WG_WARTET" = 1 ] && wg_da; then
    echo "kamailio: Tunneladresse $WG_IP ist da - Neustart mit Standorten"
    db_dump
    kill -TERM $KPID 2>/dev/null || true
    wait $KPID || true
    [ "$F2B_ON" = 1 ] && fail2ban-client stop >/dev/null 2>&1 || true
    exit 1
  fi
  # Datei für fail2ban klein halten (fail2ban merkt das Kürzen und liest von vorn)
  if [ "$F2B_ON" = 1 ] && [ "$(wc -c < "$F2BLOG")" -gt 1048576 ]; then : > "$F2BLOG"; fi
  if [ "$F2B_ON" = 1 ] && [ "$ANLAGE" = asterisk ]; then f2b_web_kuerzen; fi
  # Cisco 8941/8945: RTCP lässt sie bei Video abstürzen
  if [ "$ANLAGE" = asterisk ]; then /usr/local/bin/rtcp_sperre.sh || true; fi
  # erneuertes Zertifikat (Traefik verlängert es selbst) ohne Neustart übernehmen
  if [ "$ANLAGE" = asterisk ] && [ "$(tel_cert_update 2>/dev/null)" = changed ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl tls.reload >/dev/null 2>&1 \
      && echo "kamailio: Zertifikat für die Tischtelefone geladen" || true
  fi
  if [ "$EXT" = 1 ] && out=$(cert_update 2>/dev/null) && [ "$out" = "changed" ]; then
    kamcmd -s unix:/run/kamailio/kamailio_ctl tls.reload >/dev/null 2>&1 || true
    echo "kamailio: TLS-Zertifikat erneuert"
  fi
done
wait $KPID || true
[ "$F2B_ON" = 1 ] && fail2ban-client stop >/dev/null 2>&1 || true
