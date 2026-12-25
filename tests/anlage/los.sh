#!/bin/sh
# Testanlage lokal starten, Abläufe mit Test-Telefonen fahren, wegräumen. Braucht Docker, keine echten Geräte.
#   tests/anlage/los.sh            alle Abläufe
#   tests/anlage/los.sh S1 S4      nur diese
#   BLEIBT=1 tests/anlage/los.sh   Anlage danach stehen lassen (wegräumen: tests/anlage/los.sh --weg)
#   OHNE_EXT=1 tests/anlage/los.sh S1 A1   Kamailio ohne Zugang von außen (kein WITH_EXT, wie eine Installation
#                                  ohne Zertifikat), Abläufe D fallen weg. Ein voller Lauf fährt danach von selbst
#                                  S1 S4 S12 A1 E1 in diesem Modus (OHNE_KURZ).
#   OHNE_STANDORTE=1 tests/anlage/los.sh S1   Kamailio und rtpengine ohne Standorte (STANDORTE leer, Abläufe P fallen
#                                  weg). Ein voller Lauf fährt danach von selbst OHNE_ST_KURZ in diesem Modus.
#   OHNE_RAND=1 tests/anlage/los.sh S1   Zentrale ohne Rand-Proxy (nicht gekoppelt, kein WITH_RAND, Abläufe RP fallen
#                                  weg). Ein voller Lauf fährt danach von selbst OHNE_RAND_KURZ in diesem Modus.
#   PROJEKT=anlagetest-st NETZ=172.30.82 STANDORT_NETZ=172.30.83 RAND_NETZ=172.30.85 tests/anlage/los.sh P0
#                                  zweiter Lauf neben einem anderen: eigenes Compose-Projekt, eigene Images,
#                                  eigene Netze und Protokolle (Standard anlagetest, 172.30.78, 172.30.81, 172.30.84)
# Abläufe RP (Rand-Proxy im Netz RAND_NETZ, „draußen“: Amt, Gegenstelle, Push-Attrappe und Apps draußen; die Zentrale
#   erreicht es nur durch den Tunnel): RP1 Amt -> Anschluss (Tischtelefon innen, App draußen), RP2 App draußen hinaus,
#   RP3 Adressen, RP4 /client/v1 über Traefik des Rands, RP5–RP7 Notbetrieb (hinaus, herein mit Push, Notruf),
#   RP8 zurück, RP9 Tunnel weg im Gespräch, RP10 Ersatz Zentrale, RP11 Mehrfachanmeldung, RP12 Fälschungen,
#   RP13 toter Tunnel an der Mehrfach-Leitung (503, direkt, 110, CANCEL, Tunnel stirbt nach Klingeln/nach 100)
#   RP14 lange Gespräche über eine Leitung am Rand (je 95 s herein und hinaus, Keepalive des Rands beendet nichts)
#   RP15 Notruf einer App, Tunnel eben gestorben (Rand noch nicht im Notbetrieb): nach 3 s über die Notrufleitung des Rands
# Abläufe C (Chat intern): C1 Nachricht und Ereignis, C2 gelesen, C3 Grenzen, C4 Modul aus/an und kein Text im Protokoll
# Abläufe Z (Cisco-Telefone, Dienst cisco im Netzwerkraum der Anlage): Z1 Telefondatei per TFTP 69/HTTP 6970 und
#   gesehene MAC, Z2 Alarm-REFER, Z3 Leitungsanzeige, Z4 fremdes Abo/ohne Anmeldung, Z5 „Forts.“ ohne neuen Anruf beim Amt,
#   Z6 Hinweis-Anruf lässt das Telefon mit Abo aus, Z7 Neustart nur am Gerät
# Abläufe P (Standort-Proxy, zweiter Standort im Netz STANDORT_NETZ mit Proxy, Tunnel und Fritz!Box-Attrappe):
#   P0 Tunnel, Abruf und telrise durch den Tunnel (nur koppeln/daten), P1 Anmeldung über den Proxy, P2 Gespräch, P3 Halten/*8/Übernehmen, P4 zwei Telefone einer
#   Nummer, P5 Fritz!Box-Leitung, P6 Notbetrieb intern, P7 Notruf vor Ort (NOTRUF_TEST, nie 110/112), P8 Grenzen im
#   Notbetrieb, P9 zurück an die Zentrale, P10 Fälschungen, P11 Neustart der Zentrale, P12 gleiche LAN-Adresse an zwei
#   Standorten, P13 Tunnel ohne Quelle, P14 rtpengine des Proxys gibt nicht angenommene Anrufe frei, P15 Kürzel der
#   Fritz!Box im To eines Geräts (403), P16 Fritz!Box legt vor dem Annehmen auf (CANCEL über den Proxy), P17 Leitung
#   eines anderen Standorts aus dem Tunnel (403), P18 wg der Zentrale neu erzeugt und Rest ohne Schlüssel, P19 nur SIP
#   und RTP im Tunnel, P20 Notbetrieb: hinaus und herein über die Fritz!Box-Leitung vor Ort,
#   P22 Rückkehr nach 70 s Ausfall binnen 25 s, P23 Leitung mit Mehrfachanmeldung: im Notbetrieb meldet sie der Proxy
#   hinter NAT selbst beim Amt an (hinaus, herein, Halten, Notruf), danach wieder ab
# Abläufe F (Fax ohne CME, Faxgerät des Amts +493027995): F1 Empfang über eine aufgezeichnete Leitung ohne Ansage
#   und Aufnahme, F2 Senden über [raus] mit Minuten, F3 Ausland/110/ohne abgehende Rufnummer
# Abläufe J (Jitsi-Räume, Jigasi-Attrappe jigasi/ .33): J1 Raum vom Amt, J2 Warteraum, J3 Jigasi ruft 21, J4 Jigasi
#   nur an Anschlüsse und Gruppen, REFER 403, J5 gefälschte Kopfzeilen, J6 Raum über aufgezeichnete Leitung, J7 Adressen
# Abläufe KE (KI-Empfang, Attrappen ki/attrappe.py .34: Agent WS 9092, Home Assistant 8123): KE1 Liste nur
#   Tischtelefon, KE2 Nacht → Postfach, KE3 zu_hause, KE4 Handy mit Ankündigung und Taste 1, KE5 ohne Taste →
#   abgelehnt → Postfach, KE6 Agent tot → Rückfall, KE7 keine Aufnahme, KE8 Termin und unbekannte Person, KE9
#   gefälschtes X-Telrise-Nur, KE10 durchgestelltes Gespräch halten und mit *8 holen
# Abläufe T (SIP-Trace über HEP an telrise): T1 Gerät mit Anruf zum Amt (Abschnitt bei Asterisk, OPTIONS ausgeblendet),
#   T2 Leitung (REGISTER, Anruf vom Amt, interner Anruf nicht), T3 Beenden und Neustart von telrise schalten Kamailio
#   aus, T4 Neustart von Kamailio (Lücke, wieder an), T5 zwei Geräte mit gleicher IP
# Leitungen über Kamailio (Asterisk 5080 nur im Docker-Netz): A18 Leitung am Standort nur von Kamailio (acl), A19
#   Anmeldung beim Amt über HOST_IP:5080, fremde Adresse mit Kürzel abgelehnt, A20 Leitung ohne Anmeldung an der
#   Adresse des Amts, A21 gewährte Dauer übersteht einen Neustart von Kamailio, ohne line nur bei eindeutiger Adresse
#   A22 Dauer der Anmeldung aus dem eigenen Contact, wenn der Anbieter mehrere Bindungen nennt (Attrappe fremd:5096)
SKRIPT=$(cd "$(dirname "$0")" && pwd)/$(basename "$0")   # absolut: der volle Lauf ruft sich nach dem cd selbst auf
cd "$(dirname "$0")/../.." || exit 1
# Protokolle je Modus: der angehängte Lauf ohne Zugang von außen überschreibt die des vollen Laufs nicht
PROJEKT=${PROJEKT:-anlagetest} NETZ=${NETZ:-172.30.78} STANDORT_NETZ=${STANDORT_NETZ:-172.30.81} RAND_NETZ=${RAND_NETZ:-172.30.84}
export PROJEKT NETZ STANDORT_NETZ RAND_NETZ HOST_IP="$NETZ.20" SIP_DOMAIN=anlage.test
# ohne Standorte gibt es keinen Tunnel, also auch keinen Rand-Proxy; ohne Zugang von außen kein Zertifikat für TLS am
# Rand (die Kopplung scheiterte mit „Zertifikat für den Rand nicht übernommen“, OHNE_EXT lief gar nicht)
if [ "${OHNE_STANDORTE:-}" ] || [ "${OHNE_EXT:-}" ]; then OHNE_RAND=1; fi
LOGS=/tmp/$PROJEKT${OHNE_EXT:+-ohne-ext}${OHNE_STANDORTE:+-ohne-standorte}${OHNE_RAND:+-ohne-rand}
export TELRISE_WEB_USER=- TELRISE_WEB_PASS=-      # verlangt die Compose-Datei, im Test ohne Anmeldung
AMI_SECRET=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n'); export AMI_SECRET
ARI_PASS=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n'); export ARI_PASS
OHNE_KURZ="S1 S4 S12 A1 E1"
# ohne Standorte: Klingeln, Halten, Übernehmen, *8, wie die Apps, Hinweis-Ruf, Leitung, Echotest, Adressen
OHNE_ST_KURZ="S1 S3 S4 S8 S12 S27 A1 A16 A17 E1 D1"
# ohne Rand-Proxy: Klingeln, Halten, Übernehmen, Leitung, Ersatz-freie Leitung über Kamailio, Adressen, Standort
OHNE_RAND_KURZ="S1 S4 S12 A1 A2 A19 E1 D1 D4 P1 P2"
dc() { docker compose --project-directory . -p "$PROJEKT" -f docker-compose.anlage.yml -f tests/anlage/docker-compose.test.yml \
  ${OHNE_EXT:+-f tests/anlage/docker-compose.ohne-ext.yml} ${OHNE_STANDORTE:+-f tests/anlage/docker-compose.ohne-standorte.yml} "$@"; }
# Kamailio-Vorlage ohne CME mit und ohne WITH_EXT, mit und ohne Standorte (WITH_STANDORTE, Tunneladresse 10.99.0.1
# im Prüfcontainer an lo), mit Standorten auch mit Rand-Proxy (WITH_RAND): kamailio -c (Syntax, Module, Routen). Nicht in tests/run.sh, dessen Image hat kein
# Kamailio; hier ist das Image der Testanlage schon gebaut.
kamailio_pruefen() {
  for st in 0 1; do
  for ext in 0 1; do
  for rand in 0 1; do
    [ "$st" = 0 ] && [ "$rand" = 1 ] && continue
    if aus=$(docker run --rm --network none --cap-add NET_ADMIN --entrypoint sh -e ANLAGE=asterisk -e HOST_IP="$HOST_IP" \
        -e CME_IP="$NETZ.10" -e SIP_DOMAIN="$SIP_DOMAIN" -e EXT="$ext" -e ST="$st" -e RAND="$rand" "$PROJEKT-kamailio" -c '
        if [ "$EXT" = 1 ]; then
          mkdir -p /tls && openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=sip.anlage.test \
            -keyout /tls/key.pem -out /tls/cert.pem 2>/dev/null || exit 1
          export SIP_PUBLIC_DOMAIN=anlage.test SIP_GW_NAME=sip.anlage.test TLS_CERT_DIR=/tls
        fi
        if [ "$ST" = 1 ]; then
          ip addr add 10.99.0.1/32 dev lo || exit 1
          export STANDORTE=1 WG_NETZ=10.99.0
        fi
        # Rand-Proxy gekoppelt: Zeile "R <id>" in der Datei standorte von telrise (WITH_RAND)
        mkdir -p /data/push && printf "2 10.99.0.2\n" > /data/push/standorte
        [ "$RAND" = 1 ] && printf "R 2\n" >> /data/push/standorte
        /usr/local/bin/kamailio-entrypoint check >/tmp/k.log 2>&1 || { cat /tmp/k.log; exit 1; }
        if grep -q "kamailio: von außen" /tmp/k.log; then ist=1; else ist=0; fi
        [ "$ist" = "$EXT" ] || { echo "WITH_EXT ist $ist, erwartet $EXT"; exit 1; }
        if grep -q "^#!define WITH_STANDORTE" /run/kamailio/kamailio.cfg; then ist=1; else ist=0; fi
        [ "$ist" = "$ST" ] || { echo "WITH_STANDORTE ist $ist, erwartet $ST"; exit 1; }
        if grep -q "^#!define WITH_RAND" /run/kamailio/kamailio.cfg; then ist=1; else ist=0; fi
        [ "$ist" = "$RAND" ] || { echo "WITH_RAND ist $ist, erwartet $RAND"; exit 1; }' 2>&1); then
      echo "Kamailio-Vorlage WITH_ASTERISK, WITH_EXT=$ext, WITH_STANDORTE=$st, WITH_RAND=$rand: kamailio -c ok"
    else
      printf '%s\n' "$aus" | grep -E "ERROR|CRITICAL|WITH_EXT|WITH_STANDORTE|WITH_RAND|error" | head -5
      echo "Kamailio-Vorlage WITH_ASTERISK, WITH_EXT=$ext, WITH_STANDORTE=$st, WITH_RAND=$rand: kamailio -c FEHLER"
      return 1
    fi
  done
  done
  done
  # Vorlage des Standort-Proxys (KAMAILIO_ROLLE=standort): LAN- und Tunneladresse an lo, Kopplung als Attrappe
  if aus=$(docker run --rm --network none --cap-add NET_ADMIN --entrypoint sh "$PROJEKT-kamailio" -c '
      ip addr add 192.168.77.2/24 dev lo && ip addr add 10.99.0.2/32 dev lo || exit 1
      mkdir -p /data/wg && printf "{\"wg_ip\": \"10.99.0.2\", \"zentrale_wg_ip\": \"10.99.0.1\"}" > /data/wg/standort.json
      KAMAILIO_ROLLE=standort LAN_IP=192.168.77.2 WG_DATA=/data/wg /usr/local/bin/kamailio-entrypoint check' 2>&1); then
    echo "Kamailio-Vorlage Standort-Proxy: kamailio -c ok"
  else
    printf '%s\n' "$aus" | grep -E "ERROR|CRITICAL|error|kamailio:" | head -8
    echo "Kamailio-Vorlage Standort-Proxy: kamailio -c FEHLER"
    return 1
  fi
  # Vorlage des Rand-Proxys (KAMAILIO_ROLLE=rand): öffentliche und Tunneladresse an lo, Standardroute über lo, Dateien
  # des Abrufs als Attrappe (rand_tabellen.py wie im Betrieb); mit Zertifikat (TLS 5061) und ohne, dann mit
  # RAND_OEFFENTLICH hinter NAT (nicht auf dem Rechner: advertise)
  for tls in 1 0; do
    if aus=$(docker run --rm --network none --cap-add NET_ADMIN --entrypoint sh -e TLS="$tls" "$PROJEKT-kamailio" -c '
        ip addr add 203.0.113.5/32 dev lo && ip addr add 10.99.0.3/32 dev lo && ip route add default dev lo src 203.0.113.5 || exit 1
        mkdir -p /data/wg/rand/tls && printf "{\"wg_ip\": \"10.99.0.3\", \"zentrale_wg_ip\": \"10.99.0.1\"}" > /data/wg/standort.json
        printf "MOBanna 0123456789abcdef0123456789abcdef 21\n" > /data/wg/rand/ha1
        printf "[{\"id\": 1, \"kuerzel\": \"0123456789abcdef\", \"server\": \"198.51.100.7\", \"port\": 5060, \"transport\": \"udp\", \"benutzer\": \"k1\", \"kennwort\": \"x\", \"mehrfach\": 1}, {\"id\": 2, \"kuerzel\": \"fedcba9876543210\", \"server\": \"198.51.100.9\", \"port\": 5070, \"transport\": \"tcp\", \"benutzer\": \"k2\", \"kennwort\": \"y\", \"mehrfach\": 0}]" > /data/wg/rand/leitungen.json
        printf "{\"modus\": \"nur\", \"liste\": [\"partner.test\"]}" > /data/wg/rand/domains.json
        printf "{\"sip_gw_name\": \"sip.anlage.test\", \"sip_domain\": \"anlage.test\", \"eigene_domains\": [\"anlage.test\"]}" > /data/wg/rand/name.json
        if [ "$TLS" = 1 ]; then
          openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=sip.anlage.test \
            -keyout /data/wg/rand/tls/key.pem -out /data/wg/rand/tls/cert.pem 2>/dev/null || exit 1
        else
          export RAND_OEFFENTLICH=198.51.100.200
        fi
        KAMAILIO_ROLLE=rand WG_DATA=/data/wg /usr/local/bin/kamailio-entrypoint check >/tmp/k.log 2>&1 || { cat /tmp/k.log; exit 1; }
        if grep -q "^#!define WITH_TLS" /run/kamailio/kamailio.cfg; then ist=1; else ist=0; fi
        [ "$ist" = "$TLS" ] || { echo "WITH_TLS ist $ist, erwartet $TLS"; exit 1; }' 2>&1); then
      echo "Kamailio-Vorlage Rand-Proxy (TLS=$tls): kamailio -c ok"
    else
      printf '%s\n' "$aus" | grep -E "ERROR|CRITICAL|error|kamailio:|WITH_TLS" | head -8
      echo "Kamailio-Vorlage Rand-Proxy (TLS=$tls): kamailio -c FEHLER"
      return 1
    fi
  done
}
weg() { dc --profile test down -v --remove-orphans >/dev/null 2>&1; }

if [ "${1:-}" = --weg ]; then weg; exit 0; fi
weg
[ "${BLEIBT:-}" ] || trap weg EXIT
trap 'exit 130' INT TERM
dc up -d --build --quiet-pull >"$LOGS-start.log" 2>&1 || { tail -30 "$LOGS-start.log"; exit 1; }
kamailio_pruefen || exit 1
# Standardroute des Standorts ins LAN des Standorts (wie an einem echten Standort): Kamailio und rtpengine des Proxys
# ermitteln ihr LAN daraus (kein LAN_IP in der Testanlage). Docker legt sie sonst über das erste Netz (anlage).
dc exec -T standort-wg ip route replace default via "$STANDORT_NETZ.1" || { echo "Standardroute des Standorts nicht gesetzt"; exit 1; }
# Router des Standorts (Ablauf P23): ins „Internet“ (Netz anlage) nur mit NAT und wechselndem Port, wie an einem echten
# Anschluss ohne Portweiterleitung
printf 'table ip telrise-nat {\n chain post { type nat hook postrouting priority 100; ip saddr %s ip daddr != %s masquerade random; }\n}\n' \
  "$STANDORT_NETZ.2" "$STANDORT_NETZ.0/24" | dc exec -T standort-wg nft -f - || { echo "NAT des Standorts nicht gesetzt"; exit 1; }
# Kopplung des zweiten Standorts (bis T2 das über die Oberfläche macht): öffentlicher Schlüssel des Proxys an einrichten.py
for _ in $(seq 30); do
  STANDORT_PUB=$(dc exec -T standort-wg cat /data/wg/public.key 2>/dev/null) && [ -n "$STANDORT_PUB" ] && break
  sleep 1
done
[ -n "${STANDORT_PUB:-}" ] || { echo "standort-wg: kein öffentlicher Schlüssel"; dc logs standort-wg | tail -10; exit 1; }
# Rand-Proxy (Abläufe RP): Standardroute nach draußen (Kamailio und rtpengine des Rands nehmen ihre öffentliche Adresse
# daraus), Zertifikat der Zentrale für TLS am Rand (telrise gibt es mit dem Abruf weiter), öffentlicher Schlüssel an
# einrichten.py. Die Test-Apps draußen binden .21–.29 im Netzwerkraum der Zentrale (Netz draussen).
RAND_PUB=""
if [ -z "${OHNE_RAND:-}" ]; then
  dc exec -T rand-wg ip route replace default via "$RAND_NETZ.1" || { echo "Standardroute des Rands nicht gesetzt"; exit 1; }
  dc exec -T anlage-kamailio sh -c 'cat /tls/cert.pem' >"$LOGS-cert.pem" && dc exec -T anlage-kamailio sh -c 'cat /tls/key.pem' >"$LOGS-key.pem" &&
    dc exec -T anlage-web sh -c 'mkdir -p /data/push/tls && cat >/data/push/tls/cert.pem' <"$LOGS-cert.pem" &&
    dc exec -T anlage-web sh -c 'umask 077 && cat >/data/push/tls/key.pem' <"$LOGS-key.pem" ||
    { rm -f "$LOGS-cert.pem" "$LOGS-key.pem"; echo "Zertifikat für den Rand nicht übernommen"; exit 1; }
  rm -f "$LOGS-cert.pem" "$LOGS-key.pem"
  draussen_if=$(dc exec -T wg sh -c "ip -o -4 addr show | awk '/ $RAND_NETZ\.20\// {print \$2}'")
  for n in 21 22 23 24 25 26 27 28 29; do
    dc exec -T wg ip addr add "$RAND_NETZ.$n/24" dev "$draussen_if" 2>/dev/null
  done
  for _ in $(seq 30); do
    RAND_PUB=$(dc exec -T rand-wg cat /data/wg/public.key 2>/dev/null) && [ -n "$RAND_PUB" ] && break
    sleep 1
  done
  [ -n "$RAND_PUB" ] || { echo "rand-wg: kein öffentlicher Schlüssel"; dc logs rand-wg | tail -10; exit 1; }
fi
# Tunnel prüfen (Ablauf P0): Ping zur Zentrale und letzter Handshake, Ergebnis in das Volume, das der Test liest
tunnel_pruefen() {
  dc exec -T standort-wg sh -c '{ if ping -c1 -W2 10.99.0.1 >/dev/null 2>&1; then echo ping=ok; else echo ping=fehler; fi
    echo "handshake=$(wg show telrise-wg latest-handshakes | awk "{print \$2}")"; echo "port=$(wg show telrise-wg listen-port)"; } >/data/wg/.pruefung.tmp && mv /data/wg/.pruefung.tmp /data/wg/pruefung'
}
# Anfrage aus dem Tunnel (Abläufe P13, P17): neues INVITE über TCP an die Zentrale, erste endgültige Antwort
tunnel_anfrage() {
  dc exec -T standort-wg python3 -c '
import json, os, re, socket, secrets
k = json.load(open("/data/wg/standort.json"))
# Ablauf P17 legt vorher anfrage.ein ab: R-URI, To und zusätzliche Kopfzeilen (sonst INVITE an 22 ohne Quelle, P13)
ein = {}
try:
    ein = json.load(open("/data/wg/anfrage.ein"))
    os.unlink("/data/wg/anfrage.ein")
except OSError:
    pass
ruri = ein.get("ruri", "sip:22@%s" % k["sip_domain"])
to = ein.get("to", "<sip:22@%s>" % k["sip_domain"])
kopf = "".join(z + "\r\n" for z in ein.get("kopf", []))
s = socket.create_connection((k["zentrale_wg_ip"], 5060), 5)
s.settimeout(15)
ich = s.getsockname()
s.sendall(("INVITE %s SIP/2.0\r\nVia: SIP/2.0/TCP %s:%d;branch=z9hG4bK%s\r\nMax-Forwards: 70\r\n"
           "From: <sip:24@%s>;tag=%s\r\nTo: %s\r\nCall-ID: %s\r\nCSeq: 1 INVITE\r\n%s"
           "Contact: <sip:24@%s:%d;transport=tcp>\r\nContent-Length: 0\r\n\r\n" % (
           ruri, ich[0], ich[1], secrets.token_hex(6), k["sip_domain"], secrets.token_hex(4),
           to, secrets.token_hex(8), kopf, ich[0], ich[1])).encode())
puffer, antwort = b"", ""
while not antwort:
    try:
        teil = s.recv(65536)
    except socket.timeout:
        break
    if not teil:
        break
    puffer += teil
    for z in puffer.decode(errors="replace").split("\r\n"):
        if re.match(r"SIP/2.0 [2-6]", z):
            antwort = z
            break
open("/data/wg/.anfrage", "w").write(antwort or "keine Antwort")
' && dc exec -T standort-wg mv /data/wg/.anfrage /data/wg/anfrage
}
# Sitzungen in rtpengine des Standorts (Ablauf P14): offen (ng "list") sowie angelegt/freigegeben laut Protokoll
rtp_zaehler() {
  { dc exec -T standort-wg python3 -c '
import re, secrets, socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(3)
# Cookie je Abfrage neu: rtpengine beantwortet ein bekanntes Cookie aus dem Zwischenspeicher (alte Liste)
s.sendto(secrets.token_hex(6).encode() + b" d7:command4:list5:limiti1000ee", ("127.0.0.1", 2224))
a = s.recv(65536).decode(errors="replace")
m = re.search(r"5:callsl(.*)e6:result", a)
ids = []
if m:
    rest = m.group(1)
    while rest[:1].isdigit():
        laenge, _, rest = rest.partition(":")
        ids.append(rest[:int(laenge)])
        rest = rest[int(laenge):]
print("offen=%d ids=%s" % (len(ids), ",".join(ids)) if "2:ok" in a else "offen=fehler")'
    echo "angelegt=$(dc logs --no-color --no-log-prefix standort-rtpengine 2>&1 | grep -c "Creating new call")"
    echo "freigegeben=$(dc logs --no-color --no-log-prefix standort-rtpengine 2>&1 | grep -c "Final packet stats")"
  } | dc exec -T standort-wg sh -c 'cat >/data/wg/.rtp && mv /data/wg/.rtp /data/wg/rtp'
}
# Protokoll der Zentrale-Kamailio für die Abläufe (Abbruch-Push in P12) in das Volume, das der Test liest
kamailio_log() {
  dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep -a -E "Push an|F2B|Quelle|Parameter line|nicht zu Standort|Leitung|Cisco-Alarm" |
    dc exec -T standort-wg sh -c 'cat >/data/wg/.zentrale.log && mv /data/wg/.zentrale.log /data/wg/zentrale.log'
}
# Protokoll von telrise (Ablauf C4: der Text einer Chat-Nachricht darf nicht darin stehen)
web_log() {
  dc logs --no-color --no-log-prefix anlage-web 2>&1 |
    dc exec -T standort-wg sh -c 'cat >/data/wg/.web.log && mv /data/wg/.web.log /data/wg/web.log'
}
# Anmeldungen, die sich der Proxy für den Notbetrieb merkt (htable lokal, Abläufe P6–P10): Tabelle samt Ablaufzeit
lokal_dump() {
  dc exec -T standort-kamailio sh -c 'kamcmd -s unix:/run/kamailio/kamailio_ctl htable.store lokal >/dev/null &&
      kamcmd -s unix:/run/kamailio/kamailio_ctl db_text.dump >/dev/null && cat /data/kamailio/db/lokal_st' |
    dc exec -T standort-wg sh -c 'cat >/data/wg/.lokal && mv /data/wg/.lokal /data/wg/lokal'
}
# Protokoll von Proxy und rtpengine des Standorts (Notbetrieb, Neustarts)
proxy_log() {
  dc logs --no-color --no-log-prefix -t standort-kamailio standort-rtpengine 2>&1 |
    grep -a -E "Standort:|Notbetrieb|Notruf|kamailio:|rtpengine:" |
    dc exec -T standort-wg sh -c 'cat >/data/wg/.proxy.log && mv /data/wg/.proxy.log /data/wg/proxy.log'
}
# Standardroute im Netzwerkraum des Standorts 25 s weg (DHCP-Erneuerung): Proxy und rtpengine dürfen nicht neu starten
route_pause() {
  r=$(dc exec -T standort-wg ip -4 route show default | head -1)
  [ -n "$r" ] || return 1
  dc exec -T standort-wg ip -4 route del default
  sleep 25
  dc exec -T standort-wg sh -c "ip -4 route add $r"
  dc exec -T standort-wg sh -c 'date +%s >/data/wg/.route && mv /data/wg/.route /data/wg/route'
}
# Der Netzwerkraum des Standorts erreicht die Zentrale nur durch den Tunnel (UDP 51820) und den Abruf über HTTP
# (zentrale_url, Port 8080). Sonst fiele eine falsche Richtung in rtpengine nicht auf: Medien gingen am Tunnel vorbei.
# Dazu das Amt (.30): im Notbetrieb meldet der Proxy dort eine Leitung an (Ablauf P23).
# $1: zusätzliche Regel vorn (Ablauf P19: Weg durch den Tunnel ins Docker-Netz der Zentrale versuchen)
trennung() {
  printf 'table inet telrise-trennung\ndelete table inet telrise-trennung\ntable inet telrise-trennung {\n chain aus { type filter hook output priority 0; %s ip daddr %s.0/24 udp dport 51820 accept; ip daddr %s tcp dport 8080 accept; ip daddr %s.30 udp dport != 51820 accept; ip daddr %s.0/24 drop; }\n}\n' \
    "${1:-}" "$NETZ" "$HOST_IP" "$NETZ" "$NETZ" | dc exec -T standort-wg nft -f -
}
if [ -z "${OHNE_STANDORTE:-}" ]; then
  trennung || { echo "Netzwerkraum des Standorts nicht abgetrennt"; exit 1; }
fi
# Rand: aus dem Netz anlage nur der Tunnel (UDP 51820), die Zentrale erreicht draussen nur über ihn; ihre eigenen
# Adressen draußen (.21–.29) gehören den Test-Apps. $1 im Rand: zusätzliche Regel (Tunnel aus, Abläufe RP5–RP13), in
# beiden Richtungen: nur hinaus ließ ct established die Pakete der Zentrale noch herein (RP13 sah zwei Anrufe)
rand_trennung() {
  printf 'table inet telrise-trennung\ndelete table inet telrise-trennung\ntable inet telrise-trennung {\n chain aus { type filter hook output priority 0; %s ip daddr %s.0/24 udp dport 51820 accept; ip daddr %s.0/24 udp sport 51820 accept; ip daddr %s.0/24 drop; }\n chain ein { type filter hook input priority 0; %s ct state established,related accept; ip saddr %s.0/24 udp dport 51820 accept; ip saddr %s.0/24 drop; }\n}\n' \
    "${1:-}" "$NETZ" "$NETZ" "$NETZ" "${1:-}" "$NETZ" "$NETZ" | dc exec -T rand-wg nft -f -
}
zentrale_trennung() {
  printf 'table inet telrise-rand-trennung\ndelete table inet telrise-rand-trennung\ntable inet telrise-rand-trennung {\n chain aus { type filter hook output priority 0; ip daddr %s.0/24 ip saddr %s.21-%s.29 accept; ip daddr %s.0/24 drop; }\n chain ein { type filter hook input priority 0; ip saddr %s.0/24 ip daddr %s.21-%s.29 accept; ip saddr %s.0/24 drop; }\n}\n' \
    "$RAND_NETZ" "$RAND_NETZ" "$RAND_NETZ" "$RAND_NETZ" "$RAND_NETZ" "$RAND_NETZ" "$RAND_NETZ" "$RAND_NETZ" | dc exec -T wg nft -f -
}
if [ -z "${OHNE_RAND:-}" ]; then
  rand_trennung && zentrale_trennung || { echo "Rand und Zentrale nicht getrennt"; exit 1; }
fi
# Ergebnis eines Befehls (stdin) als Datei $1 in das Volume von rand-wg (Abläufe RP)
rand_ablegen() { dc exec -T rand-wg sh -c "cat >/data/wg/.$1 && mv /data/wg/.$1 /data/wg/$1"; }
# Protokolle von Rand-Kamailio, Zentrale-Kamailio, telrise, Asterisk (nur Zeilen der Abläufe RP) und Sitzungen in
# rtpengine des Rands
rand_log() {
  { echo "== rand"; dc logs --no-color --no-log-prefix rand-kamailio 2>&1 | grep -a -E "Notbetrieb|Leitung|Zentrale|Rand|F2B|Push|Fälsch|403|503|482|Anmeldung|kamailio:" | tail -400
    echo "== zentrale"; dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep -a -E "Rand|Leitung|Mehrfach|F2B|Quelle|482" | tail -400
    echo "== web"; dc logs --no-color --no-log-prefix anlage-web 2>&1 | grep -a -E "Rand|Ersatz|Leitung" | tail -200
    echo "== asterisk"; dc logs --no-color --no-log-prefix anlage-asterisk 2>&1 | grep -a -E "DIALSTATUS|HANGUPCAUSE|RANDTEST|Registration|registration|Unregist" | tail -200
    echo "== amt"; dc logs --no-color --no-log-prefix amt 2>&1 | grep -a -E "konto3|konto4|Registration|registration|Unregist|Contact" | tail -200
    echo "== relay"; dc logs --no-color --no-log-prefix rand-relay 2>&1 | tail -50
    # alle F2B-Zeilen ohne tail (RP11 zählt sie; mit tail -400 bliebe die Zahl bei vielen Zeilen stehen)
    echo "== f2b-zentrale"; dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep -a "F2B:"
    echo "== f2b-rand"; dc logs --no-color --no-log-prefix rand-kamailio 2>&1 | grep -a "F2B:"
  } | rand_ablegen randlog
}
# Ablauf RP12: SIP aus dem Tunnel von der Adresse des Standort-Proxys mit X-Telrise-Rand (als wäre es der Rand)
RANDFAELSCHUNG='
import secrets, socket, sys
lid = sys.argv[1]
s = socket.create_connection(("10.99.0.1", 5060), 5)
ich = s.getsockname()
sdp = "v=0\r\no=x 1 1 IN IP4 %s\r\ns=-\r\nc=IN IP4 %s\r\nt=0 0\r\nm=audio 4000 RTP/AVP 8\r\n" % (ich[0], ich[0])
inv = ("INVITE sip:+4961823333@10.99.0.1 SIP/2.0\r\nVia: SIP/2.0/TCP %s:%d;branch=z9hG4bK%s\r\nMax-Forwards: 70\r\n"
       "From: <sip:+491701234567@amt.test>;tag=f1\r\nTo: <sip:+4961823333@amt.test>\r\nCall-ID: %s@x\r\n"
       "CSeq: 1 INVITE\r\nContact: <sip:x@%s:%d;transport=tcp>\r\nX-Telrise-Rand: leitung\r\nX-Telrise-Amt-Leitung: %s\r\n"
       "X-Telrise-Quelle: 172.30.87.30:5060\r\nContent-Type: application/sdp\r\nContent-Length: %d\r\n\r\n%s") % (
    ich[0], ich[1], secrets.token_hex(6), secrets.token_hex(8), ich[0], ich[1], lid, len(sdp), sdp)
s.sendall(inv.encode())
s.settimeout(5)
roh = b""
try:
    while b"\r\n\r\n" not in roh or roh.startswith(b"SIP/2.0 1"):
        teil = s.recv(65535)
        if not teil:
            break
        roh += teil
        if roh.startswith(b"SIP/2.0 1") and b"\r\n\r\n" in roh:
            roh = roh.split(b"\r\n\r\n", 1)[1]
except socket.timeout:
    pass
print(roh.decode(errors="replace").split("\r\n", 1)[0] or "keine Antwort")
'
rand_faelschung() {
  dc exec -T standort-wg python3 -c "$RANDFAELSCHUNG" "$1" 2>&1 | rand_ablegen randfaelschung
}
rand_rtp() {
  dc exec -T rand-netz python3 -c '
import re, secrets, socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(3)
s.sendto(secrets.token_hex(6).encode() + b" d7:command4:list5:limiti1000ee", ("127.0.0.1", 2223))
a = s.recv(65536).decode(errors="replace")
m = re.search(r"5:callsl(.*)e6:result", a)
n = 0
if m:
    rest = m.group(1)
    while rest[:1].isdigit():
        laenge, _, rest = rest.partition(":")
        rest = rest[int(laenge):]
        n += 1
print("offen=%d" % n if "2:ok" in a else "offen=fehler")' 2>&1 | rand_ablegen randrtp
}
# Kopplung (einrichten.py): warten, bis Kamailio der Zentrale mit WITH_RAND neu gestartet ist
rand_warten() {
  for _ in $(seq 90); do
    if dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep -q "kamailio: Rand-Proxy gekoppelt"; then
      sleep 5
      date +%s | rand_ablegen gekoppelt
      return
    fi
    sleep 1
  done
}
# Gabel des Amts (Ablauf RP11): dieselbe Call-ID an beide Anmeldungen von konto4 (Rand und Zentrale)
gabel() {
  dc exec -T amt python3 /amt/gabel.py 2>&1 | rand_ablegen gabel
}
# Ergebnis eines Befehls (stdin) als Datei $1 in das Volume von standort-wg, das der Test liest
ablegen() { dc exec -T standort-wg sh -c "cat >/data/wg/.$1 && mv /data/wg/.$1 /data/wg/$1"; }
# Ablauf P18: wg der Zentrale wie bei einem Update neu erzeugen
wg_neu() { dc up -d --force-recreate --no-deps wg; date +%s | ablegen wgneu; }
# Ablauf P18: telrise-wg ohne Schlüssel (Rest eines abgebrochenen Starts) im Netzwerkraum der Zentrale, dann wg starten
wg_rest() {
  dc stop wg
  if dc run --rm --no-deps -T --entrypoint sh wg -c \
      'ip link del telrise-wg 2>/dev/null; ip link add telrise-wg type wireguard && [ "$(wg show telrise-wg private-key)" = "(none)" ]'; then
    e=ok
  else
    e=fehler
  fi
  dc start wg
  echo "rest=$e" | ablegen wgrest
}
wg_zustand() {
  docker inspect -f 'status={{.State.Status}} neustarts={{.RestartCount}} exit={{.State.ExitCode}}' "$(dc ps -aq wg)" | ablegen wgzustand
}
# Ablauf P19: Ports im Tunnel von beiden Seiten (offen, abgelehnt, zeit) und Weiterleitung an der Zentrale
PRUEFER='
import socket, sys
seite, ziel = sys.argv[1], sys.argv[2]
for spez in sys.argv[3:]:
    proto, port = spez.split(":")
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM if proto == "tcp" else socket.SOCK_DGRAM)
    s.settimeout(3)
    try:
        s.connect((ziel, int(port)))
        if proto == "udp":
            s.send(b"x")
            s.recv(100)
            e = "antwort"
        else:
            e = "offen"
    except ConnectionRefusedError:
        e = "abgelehnt"
    except socket.timeout:
        e = "zeit"
    except OSError as f:
        e = "fehler(%s)" % f.errno
    finally:
        s.close()
    print("%s_%s%s=%s" % (seite, proto, port, e))
'
tunnel_probe() {
  wg_ip=$(dc exec -T standort-wg sed -n 's/.*"wg_ip": *"\([0-9.]*\)".*/\1/p' /data/wg/standort.json)
  zpub=$(dc exec -T standort-wg sed -n 's/.*"zentrale_pub": *"\([^"]*\)".*/\1/p' /data/wg/standort.json)
  {
    dc exec -T standort-wg python3 -c "$PRUEFER" st 10.99.0.1 tcp:5060 tcp:8080 udp:5080
    dc exec -T wg python3 -c "$PRUEFER" ze "$wg_ip" tcp:5060 tcp:22
    # Weg ins Docker-Netz der Zentrale (Asterisk): am Standort freigeben (Trennung, AllowedIPs, Route), an der
    # Zentrale zählen, was aus telrise-wg ankommt und was weitergeleitet hinausgeht (Quelle im Tunnelnetz; die
    # verschlüsselten Pakete von WireGuard selbst tragen auch iif telrise-wg, aber die Adresse der Zentrale)
    printf 'table inet telrise-test-fw {\n chain an { type filter hook prerouting priority -300; iifname "telrise-wg" ip daddr %s.10 counter; }\n chain weiter { type filter hook postrouting priority 300; iifname "telrise-wg" ip saddr 10.99.0.0/24 oifname != "telrise-wg" counter; }\n}\n' "$NETZ" |
      dc exec -T wg nft -f -
    trennung 'oifname "telrise-wg" accept;'
    dc exec -T standort-wg sh -c "wg set telrise-wg peer '$zpub' allowed-ips 10.99.0.1/32,$NETZ.10/32 && ip route replace $NETZ.10/32 dev telrise-wg"
    if dc exec -T standort-wg ping -c2 -W2 "$NETZ.10" >/dev/null 2>&1; then echo fw_ping=ok; else echo fw_ping=fehler; fi
    dc exec -T wg nft list table inet telrise-test-fw | awk '/counter/ {n++; sub(/.*packets /, ""); print (n == 1 ? "fw_an=" : "fw_weiter=") $1}'
    dc exec -T wg nft delete table inet telrise-test-fw
    dc exec -T standort-wg sh -c "ip route del $NETZ.10/32 dev telrise-wg; wg set telrise-wg peer '$zpub' allowed-ips 10.99.0.1/32"
    trennung
  } 2>&1 | ablegen probe
}
# Ablauf P0: telrise durch den Tunnel (DNAT in wg an Port 8091): nur koppeln und daten, alles andere 404
TUNNELWEB='
import json, urllib.request, urllib.error
# koppeln mit falschem Code (Form wie token_urlsafe(16)) und gültigem Schlüssel: 403 mit Fehlertext CODE_UNGUELTIG
FALSCH = json.dumps({"code": "falschFALSCHfalsch1234", "wg_pub": "A" * 43 + "="}).encode()
for pfad, methode in (("/client/v1/standort/daten", "GET"), ("/client/v1/standort/koppeln", "POST"),
                      ("/api/anlage", "GET"), ("/", "GET"), ("/client/v1/info", "GET")):
    r = urllib.request.Request("http://10.99.0.1:8091" + pfad, method=methode,
                               data=FALSCH if methode == "POST" else None, headers={"Content-Type": "application/json"})
    fehler = ""
    try:
        e = urllib.request.urlopen(r, timeout=5).status
    except urllib.error.HTTPError as f:
        e = f.code
        try:
            fehler = str(json.loads(f.read()).get("error", ""))
        except Exception:
            fehler = "?"
    except Exception as f:
        e = "fehler(%s)" % type(f).__name__
    name = pfad.strip("/").replace("/", "_") or "wurzel"
    print("%s=%s" % (name, e))
    if methode == "POST":
        print("%s_fehler=%s" % (name, fehler.replace(" ", "_")))
'
tunnel_web() {
  { dc exec -T standort-wg python3 -c "$TUNNELWEB"
    dc exec -T standort-wg python3 -c "$PRUEFER" st 10.99.0.1 tcp:8091 tcp:8080; } 2>&1 | ablegen tunnelweb
}
rcdatei=$(mktemp)
# ohne Standorte: nichts koppeln (die Zentrale hat keinen Tunnel), Abläufe P fallen weg
if [ "${OHNE_STANDORTE:-}" ]; then STANDORT_PUB=""; fi
{ dc run --rm -T ${OHNE_EXT:+-e OHNE_EXT=1} ${OHNE_STANDORTE:+-e OHNE_STANDORTE=1} ${OHNE_RAND:+-e OHNE_RAND=1} \
    ${STANDORT_PUB:+-e STANDORT=1 -e STANDORT_PUB="$STANDORT_PUB"} ${RAND_PUB:+-e RAND_PUB="$RAND_PUB" -e RAND_ADRESSE="$NETZ.45"} \
    test python -u szenarien.py "$@"; echo $? >"$rcdatei"; } | while IFS= read -r zeile; do
  case "$zeile" in
    NEUSTART) dc kill anlage-asterisk; dc start anlage-asterisk ;;
    NEUANLEGEN) dc rm -sf anlage-asterisk; dc up -d --no-deps anlage-asterisk ;;   # wie bei einem Deployment
    SPOOLLEER) dc exec -T anlage-asterisk sh -c 'rm -rf /var/spool/asterisk/voicemail/default/*' ;;
    ASTERISKSTOPP) dc stop anlage-asterisk; dc start anlage-asterisk ;;
    WEBAUS) dc kill anlage-web ;;
    WEBAN) dc start anlage-web ;;
    SPRACHEAUS) dc stop sprache ;;
    SPRACHEKILL) dc kill sprache ;;
    SPRACHEAN) dc start sprache ;;
    TUNNELAUS) printf 'table inet telrise-test {\n chain aus { type filter hook output priority 0; udp dport 51820 drop; }\n chain ein { type filter hook input priority 0; udp sport 51820 drop; }\n}\n' | dc exec -T standort-wg nft -f - ;;
    TUNNELAN) dc exec -T standort-wg nft delete table inet telrise-test ;;
    TUNNELPRUEFEN) tunnel_pruefen ;;
    KAMAILIONEU) dc restart anlage-kamailio ;;
    PROXYNEU) dc restart standort-kamailio ;;
    KAMAILIOLOG) kamailio_log ;;
    WEBLOG) web_log ;;
    TUNNELANFRAGE) tunnel_anfrage ;;
    RTPZAEHLER) rtp_zaehler ;;
    LOKAL) lokal_dump ;;
    PROXYLOG) proxy_log ;;
    ROUTEPAUSE) route_pause ;;
    WGNEU) wg_neu ;;
    WGREST) wg_rest ;;
    WGZUSTAND) wg_zustand ;;
    TUNNELPROBE) tunnel_probe ;;
    TUNNELWEB) tunnel_web ;;
    RANDTUNNELAUS) rand_trennung 'udp dport 51820 drop; udp sport 51820 drop;' ;;
    RANDTUNNELAN) rand_trennung ;;
    RANDLOG) rand_log ;;
    RANDRTP) rand_rtp ;;
    RANDNEU) dc restart rand-kamailio ;;
    GABEL) gabel ;;
    RANDNB) dc exec -T rand-kamailio kamcmd -s unix:/run/kamailio/kamailio_ctl htable.dump nb | rand_ablegen randnb ;;
    AMTAOR3) dc exec -T amt asterisk -rx 'pjsip show aor konto3' | rand_ablegen amtaor3 ;;
    AMTAOR4) dc exec -T amt asterisk -rx 'pjsip show aor konto4' | rand_ablegen amtaor4 ;;
    WEBNEU) dc restart anlage-web ;;
    GEGENRAND) dc exec -T gegenstelle touch /tmp/dns-rand; echo ok | rand_ablegen gegenrand ;;
    GEGENZENTRALE) dc exec -T gegenstelle rm -f /tmp/dns-rand; echo ok | rand_ablegen gegenzentrale ;;
    RANDWARTEN) rand_warten ;;
    RANDFAELSCHUNG\ *) rand_faelschung "${zeile#RANDFAELSCHUNG }" ;;
    *) echo "$zeile" >&3 ;;
  esac >/dev/null 2>&1 </dev/null
done 3>&1
rc=$(cat "$rcdatei"); rm -f "$rcdatei"
# Fehler im Wählplan (fehlende Funktion, fehlendes Ziel) fallen in den Abläufen nicht immer auf.
# "Request to hangup": AmtSperre legt beide Leitungen auf, die zweite ist manchmal schon mit der ersten weg.
# Speicherfehler in Kamailio (Zentrale, Standort, Rand): doppelt freigegeben o. ä., läuft sonst still weiter
if dc logs --no-color 2>&1 | grep -aE "qm_|fm_|tlsf_" | grep -aE "BUG|CRITICAL" | head -5 | grep .; then echo "Kamailio: Speicherfehler"; rc=1; fi
if dc logs --no-color --no-log-prefix anlage-asterisk 2>&1 | grep -v "Request to hangup non-existent" | grep -E "not registered|non-existent|No such function|No application|Unable to load module|Error loading module|could not be loaded|Unable to open|does not exist in any format|Unable to find"; then rc=1; fi
# Aufzeichnung: MixMonitor kann den Eingang nicht schreiben, der Recorder scheitert an einer Datei
if dc logs --no-color --no-log-prefix anlage-asterisk 2>&1 | grep -E "MixMonitor.*(Cannot|Unable|failed)"; then rc=1; fi
if dc logs --no-color --no-log-prefix anlage-recorder 2>&1 | grep -E "Auswertung fehlgeschlagen|keine Sprachdatei|Eingang: [A-Za-z]+Error|Traceback"; then rc=1; fi
# Antworten, die topos verstümmelt: Asterisk wiederholt seine Anfrage dann
if dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep "mandatory headers missing" | head -3 | grep .; then rc=1; fi
# Modus ohne Zugang von außen: Kamailio darf ihn wirklich nicht eingeschaltet haben
if [ "${OHNE_EXT:-}" ] && dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep "kamailio: von außen"; then
  echo "OHNE_EXT: Kamailio läuft trotzdem mit Zugang von außen"; rc=1
fi
# Standorte: im normalen Lauf mit Socket im Tunnel, ohne Standorte ohne (Kamailio und rtpengine)
if [ "${OHNE_STANDORTE:-}" ]; then
  if dc logs --no-color --no-log-prefix anlage-kamailio anlage-rtpengine 2>&1 | grep -E "Standorte über|listen=tcp:10\.99"; then
    echo "OHNE_STANDORTE: Kamailio oder rtpengine laufen trotzdem mit Standorten"; rc=1
  fi
else
  dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep -q "kamailio: Standorte über den Tunnel" || {
    echo "Kamailio läuft ohne Standorte (WITH_STANDORTE fehlt)"; rc=1; }
  dc logs --no-color --no-log-prefix anlage-rtpengine 2>&1 | grep -q "Standorte über" || {
    echo "rtpengine läuft ohne Schnittstelle tunnel"; rc=1; }
  # LAN des Proxys selbst ermittelt (Schnittstelle der Standardroute, echtes Präfix), im Protokoll genannt
  if dc logs --no-color --no-log-prefix standort-kamailio 2>&1 | grep -q "Standort-Proxy im LAN"; then
    dc logs --no-color --no-log-prefix standort-kamailio 2>&1 | grep -qF "Standort-Proxy im LAN $STANDORT_NETZ.2 (UDP/TCP 5060), Netz $STANDORT_NETZ.0/24 (Schnittstelle der Standardroute)" || {
      echo "Standort-Kamailio: LAN nicht aus der Standardroute"; dc logs --no-color --no-log-prefix standort-kamailio 2>&1 | grep "kamailio:" | tail -3; rc=1; }
    dc logs --no-color --no-log-prefix standort-rtpengine 2>&1 | grep -qF "LAN $STANDORT_NETZ.2 ($STANDORT_NETZ.2/24, Schnittstelle der Standardroute)" || {
      echo "Standort-rtpengine: LAN nicht aus der Standardroute"; rc=1; }
  fi
fi
# Rand-Proxy: gekoppelt heißt WITH_RAND an der Zentrale; ohne Rand nie
if [ "${OHNE_RAND:-}" ]; then
  if dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep "Rand-Proxy gekoppelt"; then
    echo "OHNE_RAND: Kamailio der Zentrale läuft trotzdem mit Rand-Proxy"; rc=1
  fi
else
  dc logs --no-color --no-log-prefix anlage-kamailio 2>&1 | grep -q "kamailio: Rand-Proxy gekoppelt" || {
    echo "Kamailio der Zentrale läuft ohne Rand-Proxy (WITH_RAND fehlt)"; rc=1; }
fi
if [ "$rc" -ne 0 ]; then
  dc logs --no-color --timestamps > "$LOGS.log" 2>&1
  echo "Protokoll der Dienste: $LOGS.log"
fi
# Voller Lauf: danach eine Auswahl ohne Zugang von außen (Standard einer Installation ohne Zertifikat)
if [ $# -eq 0 ] && [ -z "${OHNE_EXT:-}" ] && [ -z "${OHNE_STANDORTE:-}" ] && [ -z "${OHNE_RAND:-}" ]; then
  echo "--- ohne Zugang von außen (OHNE_EXT=1): $OHNE_KURZ"
  weg
  # shellcheck disable=SC2086
  OHNE_EXT=1 sh "$SKRIPT" $OHNE_KURZ || rc=1
  echo "--- ohne Standorte (OHNE_STANDORTE=1): $OHNE_ST_KURZ"
  weg
  # shellcheck disable=SC2086
  OHNE_STANDORTE=1 sh "$SKRIPT" $OHNE_ST_KURZ || rc=1
  echo "--- ohne Rand-Proxy (OHNE_RAND=1): $OHNE_RAND_KURZ"
  weg
  # shellcheck disable=SC2086
  OHNE_RAND=1 sh "$SKRIPT" $OHNE_RAND_KURZ || rc=1
fi
exit "$rc"
