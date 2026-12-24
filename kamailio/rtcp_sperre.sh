#!/bin/sh
# Cisco 8941/8945: kein RTCP zum Telefon. Mit Firmware 9.4(2)SR3-1 (der letzten) stürzt es ab, sobald die erste
# RTCP-Meldung zum Video ankommt, also rund 5 s nach Beginn eines Videogesprächs (geprüft am 24.12.2026 am 8945).
# Ohne RTCP läuft das Bild. rtpengine kann RTCP nicht je Gerät weglassen, deshalb verwirft nftables auf dem Host die
# Pakete an die ungeraden Ports des Telefons (startMediaPort bis stopMediaPort der Telefondatei).
# Aufruf aus entrypoint.sh alle 20 s; Adressen aus den Anmeldungen (User-Agent), Tabelle inet telrise-rtcp.
CTL="${1:-unix:/run/kamailio/kamailio_ctl}"
MERK=/run/kamailio/rtcp-sperre

DUMP=$(kamcmd -s "$CTL" ul.dump 2>/dev/null) || exit 0      # Kamailio antwortet nicht: Sperre bleibt, wie sie ist
IPS=$(printf '%s\n' "$DUMP" | awk '
  /^[ \t]*Address: /    { a = $2; m = 0 }
  /^[ \t]*User-Agent: / { m = /Cisco-CP894[15]\// }
  /^[ \t]*Received: /   { if (m) { x = ($2 ~ /^sips?:/) ? $2 : a; sub(/^sips?:([^@]*@)?/, "", x); sub(/[:;>].*$/, "", x)
                                   if (x ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/) print x } }' | sort -u | paste -sd, -)
# unverändert (nach einem Neustart des Hosts ist die Tabelle weg, die Datei im Container aber noch da)
[ -f "$MERK" ] && [ "$(cat "$MERK")" = "$IPS" ] && { [ -z "$IPS" ] || nft list table inet telrise-rtcp >/dev/null 2>&1; } && exit 0
if [ -z "$IPS" ]; then
  nft delete table inet telrise-rtcp 2>/dev/null
else
  nft -f - <<N || { echo "kamailio: RTCP-Sperre für Cisco 894x gescheitert (Video lässt das Telefon abstürzen)" >&2; exit 0; }
table inet telrise-rtcp
delete table inet telrise-rtcp
table inet telrise-rtcp {
  chain aus {
    type filter hook output priority 0; policy accept;
    ip daddr { $IPS } udp dport 16384-32767 udp dport & 1 == 1 counter drop
  }
}
N
  echo "kamailio: kein RTCP an Cisco 894x ($IPS)"
fi
printf '%s' "$IPS" > "$MERK"
