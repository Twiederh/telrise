#!/bin/bash
# Baut Kamailio aus den Quellen einer festen Version (Standardmodule, dazu tls und http_client).
#   bauen.sh <Version> <SHA-256 des Archivs> <Zielordner>
# Im Zielordner liegt danach der Baum fuer / (usr/sbin/kamailio, usr/sbin/kamcmd, usr/lib64/kamailio).
# Neue Version: Zahl und Pruefsumme im Dockerfile aendern, vorher die drei Vorlagen damit pruefen (kamailio -c).
set -euo pipefail
VERSION="$1"; SUMME="$2"; ZIEL="$3"
B="$(mktemp -d)"
cd "$B"
curl -fsSL --retry 5 --retry-delay 5 -o kamailio.tar.gz "https://github.com/kamailio/kamailio/archive/refs/tags/${VERSION}.tar.gz"
echo "${SUMME}  kamailio.tar.gz" | sha256sum -c -
mkdir src && tar xzf kamailio.tar.gz -C src --strip-components=1 && cd src
make prefix=/usr include_modules="tls http_client" cfg > /dev/null
make -j"$(nproc)" all > /dev/null
make install DESTDIR="$ZIEL" > /dev/null
rm -rf "$ZIEL/usr/share/doc" "$ZIEL/usr/share/man" "$ZIEL/usr/share/kamailio" "$ZIEL/usr/etc"
find "$ZIEL/usr" -type f \( -name '*.so' -o -name kamailio -o -name kamcmd \) -exec strip --strip-unneeded {} +
# was die Vorlagen laden, muss da sein
for m in auth cfg_rpc cfgutils corex ctl db_text dialog dispatcher htable http_client ipops jsonrpcs kex maxfwd nathelper path \
         pike pv registrar rr rtimer rtpengine sanity sdpops siptrace siputils sl tcpops textops textopsx tls tm tmx topos tsilo \
         uac usrloc xhttp xlog; do
  [ -n "$(find "$ZIEL/usr" -name "$m.so")" ] || { echo "Modul $m fehlt im Ergebnis" >&2; exit 1; }
done
"$ZIEL/usr/sbin/kamailio" -v | grep -q "^version: kamailio ${VERSION} "
[ -x "$ZIEL/usr/sbin/kamcmd" ]
cd / && rm -rf "$B"
