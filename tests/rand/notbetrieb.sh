# Sonde Notbetrieb am Rand-Proxy: Zentrale (Attrappe) verstummt, Rand übernimmt; Anbieter, Push-Relay und rtpengine sind
# Attrappen, kein Netz. Kamailio-Image bauen, dann:
#   docker build -t telrise-kamailio-sonde kamailio
#   docker run --rm --network none --cap-add NET_ADMIN -v "$PWD/tests/rand:/hn:ro" --entrypoint sh telrise-kamailio-sonde /hn/notbetrieb.sh
# Erwartet: „ALLE OK“. Kennwort, Kürzel und Zertifikat nur für die Sonde; der Anbieter ist eine Attrappe (nie eine echte
# Leitung, Notruf 110 geht nur an sie).
set +e
ip addr add 203.0.113.5/32 dev lo; ip addr add 10.99.0.3/32 dev lo
ip route add default dev lo src 203.0.113.5
ip addr add 10.99.0.1/32 dev lo; ip addr add 198.51.100.50/32 dev lo; ip addr add 198.51.100.60/32 dev lo; ip addr add 198.51.100.70/32 dev lo
ip addr add 198.51.100.51/32 dev lo; ip addr add 198.51.100.61/32 dev lo
mkdir -p /data/wg/rand/tls && cd /data/wg/rand/tls
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=rand.test -keyout key.pem -out cert.pem >/dev/null 2>&1
printf '{"wg_ip":"10.99.0.3","zentrale_wg_ip":"10.99.0.1"}' > /data/wg/standort.json
HA1=$(printf 'mobanna:example.test:probe-kw' | md5sum | cut -d' ' -f1)
printf "mobanna $HA1 21\n" > /data/wg/rand/ha1
printf '[{"id":1,"kuerzel":"0123456789abcdef","server":"198.51.100.60","port":5060,"transport":"udp","benutzer":"konto","kennwort":"sonde","mehrfach":false,"ersatz":true,"ersatz_aktiv":false,"format":"national","nummern":["+493027990"]}]' > /data/wg/rand/leitungen.json
printf '[{"nummer":"21","abgehend":"+493027990","ausland":0,"vorwahl":"3027"}]' > /data/wg/rand/anschluesse.json
printf '[{"nummer":"+493027990","anschluss":"21"}]' > /data/wg/rand/rufnummern.json
printf '{"notruf_leitung":1,"ersatz_nach":20,"notrufe":["110","112"]}' > /data/wg/rand/notbetrieb.json
printf '{"modus":"alle","liste":[]}' > /data/wg/rand/domains.json
printf '{"sip_gw_name":"sip.example.test","sip_domain":"example.test","eigene_domains":["example.test"]}' > /data/wg/rand/name.json
python3 /hn/rtpengine_attrappe.py > /tmp/rtp.log 2>&1 &
sleep 0.5
F2B=0 KAMAILIO_ROLLE=rand WG_DATA=/data/wg /usr/local/bin/kamailio-entrypoint > /tmp/x.log 2>&1 &
i=0; until kamcmd -s unix:/run/kamailio/kamailio_ctl core.uptime >/dev/null 2>&1 || [ $i -ge 60 ]; do sleep 1; i=$((i+1)); done
sleep 1
python3 /hn/notbetrieb.py; rc=$?
echo "==== Protokoll ===="; grep -vE "rtpengine|socket_info|tm.c|tls_" /tmp/x.log | tail -60
# Kennwort der Leitung und Kürzel nie im Protokoll
if grep -q "sonde\|0123456789abcdef" /tmp/x.log; then echo "FEHL Kennwort oder Kürzel im Protokoll"; rc=1; else echo "OK   kein Kennwort, kein Kürzel im Protokoll"; fi
exit $rc
