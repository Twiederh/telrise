#!/bin/sh
# Test-CA und TLS-Zertifikat für Pebbles ACME-Schnittstelle (tests/installation/los.sh): lego in telrise prüft die
# Verbindung zu https://<PEBBLE_IP>:14000 gegen ca.pem (LEGO_CA_CERTIFICATES). Pebbles eigenes Testzertifikat lautet
# nur auf localhost. Aufruf: zertifikat.sh <ordner> <PEBBLE_IP>
set -e
d=$1 ip=$2
cd "$d"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 2 -subj /CN=telriseinst-Test-CA \
    -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign \
    -keyout ca.key -out ca.pem 2>/dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -subj /CN=pebble \
    -keyout pebble.key -out pebble.csr 2>/dev/null
printf 'subjectAltName=IP:%s,DNS:pebble\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' "$ip" >ext.cnf
openssl x509 -req -in pebble.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 2 -extfile ext.cnf \
    -out pebble.pem 2>/dev/null
rm -f pebble.csr ext.cnf ca.key ca.srl
chmod 0644 ca.pem pebble.pem pebble.key
