#!/bin/sh
# Gegenstelle draußen (Abläufe D): Asterisk aus dem Image der Anlage, nur TLS 5061, selbstsigniertes Zertifikat.
# Nimmt Anrufe an Adressen in fremd.test, gesperrt.test und a.gesperrt.test an (Echo) und ruft per AMI-Originate
# Adressen der Anlage an (Kontext raus). Dazu DNS für die Test-Domains (dns.py, Kamailio und Asterisk lesen
# /etc/hosts nicht).
set -e
cp /opt/telrise/modules.conf /etc/asterisk/modules.conf
printf 'load => app_echo.so\nload => func_hangupcause.so\nload => res_pjsip_history.so\nload => app_transfer.so\n' >> /etc/asterisk/modules.conf
# Set(DB(…)) in Kanälen aus AMI-Originate ("Dangerous function"), nur hier
sed -i 's/^\[options\]$/[options]\nlive_dangerously = yes/' /etc/asterisk/asterisk.conf
mkdir -p /tmp/tls
openssl req -x509 -newkey rsa:2048 -nodes -days 3 -subj /CN=fremd.test -keyout /tmp/tls/key.pem -out /tmp/tls/cert.pem 2>/dev/null
for f in pjsip extensions manager; do
  sed -e "s|@KENNWORT@|$AMI_SECRET|g" -e "s|@ANLAGE@|$ANLAGE_IP|g" -e "s|@RAND@|${RAND_IP:-127.0.0.1}|g" "/gegenstelle/$f.conf" > "/etc/asterisk/$f.conf"
done
python3 /gegenstelle/dns.py &
exec asterisk -f -vv
