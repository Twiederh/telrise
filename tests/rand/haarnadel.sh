# Sonde Haarnadel am Rand-Proxy (App über den Rand an eine Adresse, derselbe Anruf kommt von der Zentrale zurück).
# Kamailio-Image bauen, dann (ohne Netz, Adressen an lo, Zentrale/Gegenstelle/rtpengine als Attrappen):
#   docker build -t telrise-kamailio-sonde kamailio
#   docker run --rm --network none --cap-add NET_ADMIN -v "$PWD/tests/rand:/hn:ro" --entrypoint sh telrise-kamailio-sonde /hn/haarnadel.sh
# Auch mit -e HN_MODUS=leer (Geheimnis fehlt: Teil der App 404) und -e HN_MODUS=rr (Haarnadel mit Record-Route: 400).
# Erwartet: „ALLE OK“, rtpengine-Attrappe sieht <ci> und z-<ci> getrennt. Kennwort und Zertifikate nur für die Sonde.
set +e
ip addr add 203.0.113.5/32 dev lo; ip addr add 10.99.0.3/32 dev lo
ip route add default dev lo src 203.0.113.5
ip addr add 10.99.0.1/32 dev lo; ip addr add 198.51.100.50/32 dev lo; ip addr add 198.51.100.51/32 dev lo; ip addr add 203.0.113.9/32 dev lo; ip addr add 198.51.100.52/32 dev lo
mkdir -p /data/wg/rand/tls /pki && cd /pki
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=Probe-CA -keyout ca.key -out ca.pem >/dev/null 2>&1
for n in rand x; do
  openssl req -newkey rsa:2048 -nodes -subj /CN=$n.test -keyout $n.key -out $n.csr >/dev/null 2>&1
  openssl x509 -req -in $n.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 1 -out $n.pem >/dev/null 2>&1
done
cat ca.pem >> /etc/ssl/certs/ca-certificates.crt
cp rand.pem /data/wg/rand/tls/cert.pem; cp rand.key /data/wg/rand/tls/key.pem
printf '{"wg_ip":"10.99.0.3","zentrale_wg_ip":"10.99.0.1"}' > /data/wg/standort.json
HA1=$(printf 'mobanna:example.test:probe-kw' | md5sum | cut -d' ' -f1)
printf "mobanna $HA1 21\n" > /data/wg/rand/ha1
printf '[]' > /data/wg/rand/leitungen.json
printf '{"modus":"alle","liste":[]}' > /data/wg/rand/domains.json
printf '{"sip_gw_name":"sip.example.test","sip_domain":"example.test","eigene_domains":["example.test"]}' > /data/wg/rand/name.json
python3 /hn/rtpengine_attrappe.py > /tmp/rtp.log 2>&1 &
sleep 0.5
F2B=0 KAMAILIO_ROLLE=rand WG_DATA=/data/wg /usr/local/bin/kamailio-entrypoint > /tmp/x.log 2>&1 &
i=0; until kamcmd -s unix:/run/kamailio/kamailio_ctl core.uptime >/dev/null 2>&1 || [ $i -ge 60 ]; do sleep 1; i=$((i+1)); done
sleep 2
# HN_MODUS=leer: Geheimnis für telrise-a aus der htable nehmen (Kamailio läuft weiter, Prüfung fail-closed)
[ "${HN_MODUS:-}" = leer ] && kamcmd -s unix:/run/kamailio/kamailio_ctl htable.delete geheim ra
HN_MODUS="${HN_MODUS:-}" python3 /hn/haarnadel.py; rc=$?
echo "==== rtpengine-Attrappe ===="; cat /tmp/rtp.log
echo "==== htable art/artq ===="; kamcmd -s unix:/run/kamailio/kamailio_ctl htable.dump art | grep -E "name|value" | paste - - ; kamcmd -s unix:/run/kamailio/kamailio_ctl htable.dump artq | grep -E "name|value" | paste - -
echo "==== Protokoll ===="; grep -vE "rtpengine|socket_info|tm.c|tls_" /tmp/x.log | tail -40
exit $rc
