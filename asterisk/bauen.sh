#!/bin/bash
# Baut Asterisk aus dem offiziellen Release-Archiv, nur mit den Modulen aus modules.conf (autoload=no).
#   bauen.sh <Version> <SHA-256 des Archivs> <modules.conf> <Zielordner>
# Im Zielordner liegt danach der Baum fuer / (usr/sbin/asterisk, usr/lib/asterisk/modules, usr/share/asterisk).
# Neue Version: Zahl und Pruefsumme im Dockerfile aendern (asterisk-<Version>.sha256 neben dem Archiv bei GitHub).
# Scheitert danach der Start an "missing dependency", fehlt das genannte Modul in modules.conf.
set -euo pipefail
VERSION="$1"; SUMME="$2"; MODULE="$3"; ZIEL="$4"
B="$(mktemp -d)"
cd "$B"
curl -fsSL --retry 5 --retry-delay 5 -o asterisk.tar.gz \
  "https://github.com/asterisk/asterisk/releases/download/${VERSION}/asterisk-${VERSION}.tar.gz"
echo "${SUMME}  asterisk.tar.gz" | sha256sum -c -
mkdir src && tar xzf asterisk.tar.gz -C src --strip-components=1 && cd src
# pjproject liegt Asterisk bei (eigene Pruefsumme im Quellbaum); alles, was die Anlage nicht laedt, bleibt weg
./configure --prefix=/usr --sysconfdir=/etc --localstatedir=/var --with-pjproject-bundled --with-jansson \
  --without-x11 --without-gtk2 --without-postgres --without-mysqlclient --without-ldap --without-radius \
  --without-unixodbc --without-iksemel --without-dahdi --without-pri --without-ss7 --without-netsnmp \
  --without-curl --without-speex --without-speexdsp --without-ogg --without-vorbis > /dev/null
make menuselect.makeopts > /dev/null
gewaehlt=$(grep -o '^load => [a-z_0-9]*\.so' "$MODULE" | sed 's/^load => //; s/\.so$//')
[ -n "$gewaehlt" ]
# --disable-all nimmt auch BUILD_NATIVE heraus: Das Image laeuft auf anderen Prozessoren als der Bau
# shellcheck disable=SC2046
menuselect/menuselect --disable-all --enable OPTIONAL_API $(for m in $gewaehlt; do printf -- '--enable %s ' "$m"; done) \
  menuselect.makeopts
for m in $gewaehlt; do
  if grep -v BUILD_DEPS menuselect.makeopts | grep -Eq "^MENUSELECT_[A-Z_]+=(.* )?$m( |\$)"; then
    echo "Modul $m laesst sich nicht bauen (fehlt eine Bibliothek?)" >&2; exit 1
  fi
done
# Datenordner wie im frueheren Ubuntu-Paket, siehe etc-anlage/asterisk.conf
make -j"$(nproc)" ASTDATADIR=/usr/share/asterisk > /dev/null
make install ASTDATADIR=/usr/share/asterisk DESTDIR="$ZIEL" > /dev/null
rm -rf "$ZIEL/var/run" "$ZIEL/usr/include" "$ZIEL/usr/share/man"
strip --strip-unneeded "$ZIEL"/usr/sbin/asterisk "$ZIEL"/usr/lib/libasterisk*.so.* "$ZIEL"/usr/lib/asterisk/modules/*.so
for m in $gewaehlt; do [ -f "$ZIEL/usr/lib/asterisk/modules/$m.so" ] || { echo "Modul $m fehlt im Ergebnis" >&2; exit 1; }; done
LD_LIBRARY_PATH="$ZIEL/usr/lib" "$ZIEL/usr/sbin/asterisk" -V | grep -qx "Asterisk ${VERSION}"
cd / && rm -rf "$B"
