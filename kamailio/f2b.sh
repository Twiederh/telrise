#!/bin/sh
# fail2ban für die Web-Ports 80/443 (Jail telrise): Fehlversuche aus fehlversuche.py ("F2B: … von <IP>").
#   . f2b.sh; f2b_web <Datei> <ignoreip>   ergänzt das Jail im fail2ban des SIP-Servers (entrypoint.sh)
#   f2b.sh dienst                          eigener Dienst (Stack push-zentrale): Datei F2B_DATEI, Stand für die
#                                          Oberfläche alle 10 s als sperren.json daneben (f2b_stand.py)
# Gesperrt wird vor DNAT (prerouting, -150), damit es auch für von Docker veröffentlichte Ports gilt: Die laufen
# durch forward, nicht durch input. Eigene Tabelle inet telrise-f2b, IPv4 und IPv6.
# Entsperren: fail2ban-client set telrise unbanip <IP>
F2B_WEB_LOG=${F2B_WEB_LOG:-/run/telrise-f2b-web.log}

f2b_web() {
  nft delete table inet cme-web-f2b 2>/dev/null || true   # Tabelle aus cme-web (bis 1.0), fail2ban sperrt neu in telrise-f2b
  : > "$F2B_WEB_LOG"
  # über eine eigene Datei: die Quelle entsteht erst beim ersten Fehlversuch, fail2ban startet ohne sie nicht
  tail -n0 -F "$1" >> "$F2B_WEB_LOG" 2>/dev/null &
  cat > /etc/fail2ban/filter.d/telrise.conf <<'F2BF'
[Definition]
failregex = ^.*F2B: .* von <HOST>$
ignoreregex =
datepattern = {NONE}
F2BF
  cat > /etc/fail2ban/jail.d/telrise.local <<F2BJ
[telrise]
enabled = true
backend = polling
filter = telrise
logpath = $F2B_WEB_LOG
maxretry = ${F2B_WEB_MAXRETRY:-20}
findtime = ${F2B_WEB_FINDTIME:-10m}
bantime = ${F2B_WEB_BANTIME:-1h}
bantime.increment = true
bantime.maxtime = 4w
ignoreip = $2
action = nftables[type=multiport, actname=nft-web, name=telrise, table=telrise-f2b, chain_hook=prerouting, chain_priority=-150, blocktype=drop, port="80,443", protocol=tcp]
F2BJ
}

# Zweites Jail telrise-sip-langsam: wer unter F2B_MAXRETRY je F2B_FINDTIME bleibt, es aber den ganzen Tag über versucht.
# Einstellungen (Datei, ignoreip, Ports) aus dem Jail telrise-sip, Tabelle und Mengen mit eigenem Namen.
f2b_langsam() {
  sed -e 's/^\[telrise-sip\]/[telrise-sip-langsam]/' -e "s/^maxretry = .*/maxretry = ${F2B_LANGSAM_MAXRETRY:-20}/" \
    -e "s/^findtime = .*/findtime = ${F2B_LANGSAM_FINDTIME:-1d}/" -e "s/^bantime = .*/bantime = ${F2B_LANGSAM_BANTIME:-1w}/" \
    -e 's/name=telrise-sip-/name=telrise-lsip-/' /etc/fail2ban/jail.d/telrise-sip.local > /etc/fail2ban/jail.d/telrise-sip-langsam.local
}

# Datei klein halten (fail2ban merkt das Kürzen und liest von vorn)
f2b_web_kuerzen() {
  if [ -f "$F2B_WEB_LOG" ] && [ "$(wc -c < "$F2B_WEB_LOG")" -gt 1048576 ]; then : > "$F2B_WEB_LOG"; fi
}

if [ "${1:-}" = dienst ]; then
  set -eu
  if [ "${F2B:-1}" != 1 ]; then echo "fail2ban: aus (F2B=${F2B})"; exec sleep infinity; fi
  nft list tables >/dev/null 2>&1 || { echo "fail2ban: nftables nicht erlaubt (im Stack cap_add: NET_ADMIN setzen)" >&2; exit 1; }
  mkdir -p /run/fail2ban /data/fail2ban
  rm -f /run/fail2ban/* /etc/fail2ban/jail.d/*.conf /etc/fail2ban/jail.d/*.local
  printf '[Definition]\nlogtarget = STDERR\ndbfile = /data/fail2ban/fail2ban.sqlite3\ndbpurgeage = 7d\n' > /etc/fail2ban/fail2ban.local
  f2b_web "${F2B_DATEI:?F2B_DATEI = Datei mit den Fehlversuchen}" \
    "127.0.0.1/8 ::1 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 ${F2B_IGNOREIP:-}"
  fail2ban-client -t >/dev/null || exit 1
  echo "fail2ban an – ${F2B_WEB_MAXRETRY:-20} Fehlversuche in ${F2B_WEB_FINDTIME:-10m} sperren TCP 80,443 für ${F2B_WEB_BANTIME:-1h}"
  fail2ban-server -f -x &
  PID=$!
  trap 'fail2ban-client stop >/dev/null 2>&1 || true; wait $PID || true; exit 0' TERM INT
  STAND=$(dirname "$F2B_DATEI")/sperren.json
  GEMELDET=0
  while kill -0 $PID 2>/dev/null; do
    sleep 10 &
    wait $! || true
    f2b_web_kuerzen
    if ! python3 /usr/local/bin/f2b_stand.py --datei "$STAND" "web=$F2B_DATEI" 2>/dev/null && [ $GEMELDET = 0 ]; then
      GEMELDET=1
      echo "fail2ban: $STAND nicht beschreibbar, die Oberfläche zeigt keine Sperren (Volume fehlversuche ohne :ro einbinden)" >&2
    fi
  done
  exit 1
fi
