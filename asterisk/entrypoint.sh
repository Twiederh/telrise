#!/bin/bash
# Startet Asterisk als Anlage hinter Kamailio (SIP auf UDP 5080). Konfiguration aus Vorlagen + Umgebungsvariablen.
set -euo pipefail

# Den Betrieb vor einer Cisco CME gibt es nicht mehr: Ein alter Stack soll nicht still als etwas anderes starten
ANLAGE="${ANLAGE:-asterisk}"
if [ "$ANLAGE" != asterisk ]; then
  echo "ANLAGE=$ANLAGE gibt es nicht mehr: Telrise läuft nur noch ohne CME (ANLAGE=asterisk, Stack aus installation/)." >&2
  exec sleep infinity
fi

missing=""
[ -n "${HOST_IP:-}" ] || missing="$missing VM_HOST_IP"
[ -n "${AMI_SECRET:-}" ] || missing="$missing VM_AMI_SECRET"
if [ -n "$missing" ]; then
  # Nicht neu starten lassen, sondern warten, bis die Variablen gesetzt sind
  echo "Voicemail nicht eingerichtet, es fehlt:$missing (im Stack setzen und neu deployen)"
  exec sleep infinity
fi
# Neuere Docker-Versionen geben Containern ein riesiges Datei-Limit (~1 Mrd.).
# Asterisk bleibt damit beim Start nach den Codecs haengen -> Limit senken.
ulimit -n "${ASTERISK_NOFILE:-65536}" 2>/dev/null || true
RTP_START="${RTP_START:-40200}"
RTP_END="${RTP_END:-40379}"   # 40380-40399: UDPTL (T.38, etc-anlage/udptl.conf)
# Eigenes Docker-Netz: dort spricht Asterisk direkt, sonst mit HOST_IP
LOCAL_NET="${LOCAL_NET:-$( (ip -o -4 route show scope link 2>/dev/null || true) | awk 'NR==1 {print $1}')}"
LOCAL_NET="${LOCAL_NET:-172.16.0.0/12}"

# Übergang von cme-web: Der Ordner hieß /etc/asterisk/cme. Eine ältere Compose-Datei hängt das Volume noch dort ein, und
# schon erzeugte Dateien darin nennen den alten Pfad, bis telrise sie neu schreibt. Ein Verweis macht beide Namen gültig.
if grep -q ' /etc/asterisk/cme ' /proc/mounts; then
  [ -e /etc/asterisk/telrise ] || ln -s cme /etc/asterisk/telrise
else
  mkdir -p /etc/asterisk/telrise
  [ -e /etc/asterisk/cme ] || ln -s telrise /etc/asterisk/cme
fi
for f in mailboxes.conf queues.conf; do
  [ -e "/etc/asterisk/telrise/$f" ] || : > "/etc/asterisk/telrise/$f"
done
mkdir -p /etc/asterisk/telrise/sounds /etc/asterisk/telrise/moh /var/spool/asterisk/voicemail/fax/out

sources=(/opt/telrise/*.conf)
# Wartemusik, bis telrise die Datei geschrieben hat
[ -s /etc/asterisk/telrise/musiconhold.conf ] || printf '[default]\nmode=files\ndirectory=/usr/share/asterisk/moh\n' > /etc/asterisk/telrise/musiconhold.conf
# AstDB: gehaltene Gespraeche (held/...) zeigten nach einem Neustart auf fremde Kanaele. Von den verbrauchten Minuten
# der Leitungen bleibt der heutige Tag, sonst hebt ein Neustart die Grenze auf.
python3 - <<'PY' || rm -f /var/lib/asterisk/astdb.sqlite3*
import os, sqlite3, time
p = "/var/lib/asterisk/astdb.sqlite3"
if os.path.exists(p):
  c = sqlite3.connect(p)
  c.execute("DELETE FROM astdb WHERE key NOT LIKE '/minuten/%/' || ?", (time.strftime("%Y%m%d"),))
  c.commit()
PY
[ -e /etc/asterisk/telrise/confbridge_anlage.conf ] || : > /etc/asterisk/telrise/confbridge_anlage.conf
[ -e /etc/asterisk/telrise/pjsip_anlage.conf ] || : > /etc/asterisk/telrise/pjsip_anlage.conf
[ -e /etc/asterisk/telrise/extensions_confwait.conf ] || : > /etc/asterisk/telrise/extensions_confwait.conf
[ -e /etc/asterisk/telrise/extensions_anlage.conf ] || printf '[von-geraet]\n[anschluss]\n[abgehend]\n[leitung]\n[eigene]\n[postfach]\n' > /etc/asterisk/telrise/extensions_anlage.conf
for src in "${sources[@]}"; do
  sed -e "s|@HOST_IP@|${HOST_IP}|g" \
      -e "s|@AMI_SECRET@|${AMI_SECRET}|g" -e "s|@LOCAL_NET@|${LOCAL_NET}|g" \
      -e "s|@RTP_START@|${RTP_START}|g" -e "s|@RTP_END@|${RTP_END}|g" \
      "$src" > "/etc/asterisk/$(basename "$src")"
  chmod 640 "/etc/asterisk/$(basename "$src")"
done

# Spracherkennung im Ansagemenue: Dienst sprache (sprache_dienst.py) per AEAP. Der Abschnitt heisst wie die Engine in
# SpeechCreate(sprache). codecs=slin16: Asterisk schickt immer 16 kHz (der Codec heisst bei 8 und 16 kHz "slin").
# Ist der Dienst nicht da, scheitert nur SpeechCreate, das Menue spielt dann wie ohne Erkennung.
printf '[sprache]\ntype=client\nurl=%s\nprotocol=speech_to_text\ncodecs=slin16\n' \
  "${SPRACHE_URL:-ws://sprache:9091}" > /etc/asterisk/aeap.conf
chmod 640 /etc/asterisk/aeap.conf

# KI-Empfang (nur ohne CME): ARI-Benutzer telrise fuer telrise. Ohne ARI_PASS kein Benutzer, Stasis(ki-empfang) kehrt dann
# sofort zurueck und der Wählplan nimmt den Rueckfall. Das Kennwort steht nur in dieser Datei (0640), nie in argv.
if [ -n "${ARI_PASS:-}" ]; then
  printf '[general]\nenabled=yes\n\n[telrise]\ntype=user\nread_only=no\npassword=%s\n' "$ARI_PASS" > /etc/asterisk/ari.conf
else
  printf '[general]\nenabled=yes\n' > /etc/asterisk/ari.conf
fi
chmod 640 /etc/asterisk/ari.conf

mkdir -p /var/spool/asterisk/voicemail/default /run/asterisk
# Eingang des Recorders (Aufzeichnung ohne CME, Volume aufnahmen): Asterisk schreibt, telrise legt <id>.info.json dazu, der
# Recorder liest und loescht. Alle drei laufen mit uid 10001 (Recorder mit --clear-groups, also nur ueber den Besitzer);
# ein neues Volume gehoert aber root, wenn ein anderer Container es zuerst eingehaengt hat.
mkdir -p /var/spool/asterisk/aufnahme
chown -R asterisk:asterisk /etc/asterisk /var/spool/asterisk /var/lib/asterisk /var/log/asterisk /run/asterisk
chmod -R g+rwX,u+rwX /etc/asterisk/telrise /var/spool/asterisk/voicemail
if [ -d /var/spool/asterisk/aufnahme ]; then chmod 775 /var/spool/asterisk/aufnahme; fi

echo "Asterisk: HOST_IP=${HOST_IP} LOCAL_NET=${LOCAL_NET} RTP ${RTP_START}-${RTP_END} Sprache ${SPRACHE_URL:-ws://sprache:9091}"
# Beim Anhalten (Update, Neustart) erst alle Gespräche auflegen: Von selbst beendet Asterisk sie bei SIGTERM nicht, die
# Telefone blieben ohne Ton offen. Kamailio wartet beim Anhalten so lange (kamailio/entrypoint.sh), Docker gibt 10 s.
asterisk -f -U asterisk -G asterisk -vv &
APID=$!
stop() {
  trap '' TERM INT
  if asterisk -rx 'channel request hangup all' 2>/dev/null | grep -q 'Requested Hangup'; then sleep 2; fi
  kill -TERM "$APID" 2>/dev/null || true
}
trap stop TERM INT
RC=0
wait "$APID" || RC=$?
# Ein Signal unterbricht wait: weiter warten, bis Asterisk wirklich beendet ist
while kill -0 "$APID" 2>/dev/null; do RC=0; wait "$APID" || RC=$?; done
exit "$RC"
