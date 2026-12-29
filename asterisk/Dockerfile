# Asterisk der Anlage hinter Kamailio (Ansagen deutsch)

# res_aeap (Anbindung der Spracherkennung) aus Asterisk 20.6 haengt beim Abbau der Verbindung manchmal endlos in
# pthread_join: der Anrufer bleibt in SpeechDestroy stehen. Hier nur dieses Modul neu, gleiche Quellen mit Korrektur.
# Andere Asterisk-Version im Paket: Bau scheitert, dann Quellen und Patch pruefen (ab 20.x im Original behoben).
FROM ubuntu:24.04 AS aeap
ENV DEBIAN_FRONTEND=noninteractive
COPY aeap/ /aeap/
RUN apt-get update \
 && apt-get install -y --no-install-recommends asterisk-dev gcc libc6-dev libjansson-dev libssl-dev curl ca-certificates patch \
 && dpkg-query -W -f '${Version}' asterisk-dev | grep -q '^1:20\.6\.0~' \
 && mkdir -p /src/res/res_aeap && cd /src/res \
 && while read -r _ f; do curl -fsSL --retry 5 --retry-delay 5 -o "$f" \
      "https://raw.githubusercontent.com/asterisk/asterisk/20.6.0/res/$f" || exit 1; done < /aeap/quellen.sha256 \
 && sha256sum -c /aeap/quellen.sha256 && patch -d /src -p1 < /aeap/res_aeap.patch \
 && sed 's/LINKER_SYMBOL_PREFIX//' res_aeap.exports.in > exports \
 && gcc -shared -fPIC -O2 -g -Wall -D_GNU_SOURCE -DAST_MODULE='"res_aeap"' -DAST_MODULE_SELF_SYM=__internal_res_aeap_self \
      -I. -Wl,--version-script=exports -o /res_aeap.so res_aeap.c res_aeap/*.c -ljansson

FROM ubuntu:24.04
ARG TELRISE_VERSION=1.0.0
LABEL org.opencontainers.image.version=$TELRISE_VERSION
ENV TELRISE_VERSION=$TELRISE_VERSION

ENV DEBIAN_FRONTEND=noninteractive TZ=Europe/Berlin
# Benutzer asterisk bekommt die UID von telrise (10001), damit beide die Volumes teilen koennen
# apt-get upgrade: Sicherheitsaktualisierungen der Distribution (OpenSSL, glibc ...) bei jedem Bau. Asterisk selbst kommt
# aus Ubuntu 24.04 "universe" (1:20.6.0~...), dort ohne zugesagte Sicherheitspflege: CVE-Stand von Hand pruefen
# (29.12.: ueber 100 offene Eintraege, behoben erst ab 20.20.1; siehe CLAUDE.md "Asterisk-Paket"). Die Version
# haelt nichts fest ausser der Pruefung unten (res_aeap): Liefert Ubuntu eine andere, scheitert der Bau absichtlich.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends asterisk asterisk-modules asterisk-core-sounds-en \
      asterisk-prompt-de iproute2 tzdata python3 ca-certificates libtiff-tools \
      asterisk-moh-opsound-wav \
 && rm -rf /var/lib/apt/lists/* \
 && OLD_UID=$(id -u asterisk) && OLD_GID=$(id -g asterisk) \
 && groupmod -g 10001 asterisk && usermod -u 10001 -g 10001 asterisk \
 && { find / -xdev \( -uid "$OLD_UID" -o -gid "$OLD_GID" \) -exec chown -h asterisk:asterisk {} + || true; } \
 && chown -R asterisk:asterisk /etc/asterisk /var/lib/asterisk /var/spool/asterisk /var/log/asterisk

# Deutsche Ansagen von asterisksounds.org (2.11.19, 16 kHz, CC BY-SA 3.0 - LICENSE.txt liegt im Ordner).
# Die Ansagen aus asterisk-prompt-de sind 8-kHz-GSM und zu 80 % uebersteuert: mit G.722 (CME, sipgate) hoert man
# das als Knacksen. Die Domain asterisksounds.org gehoert nicht mehr dem Projekt - deshalb die Originaldateien
# aus dem Internet Archive, geprueft gegen die SHA-256 aus dem OpenEmbedded-Rezept asterisk-sounds-de.
# Gleichnamige Dateien aus asterisk-prompt-de werden entfernt (sonst nimmt Asterisk fuer a-law/u-law evtl. GSM);
# was im neuen Satz fehlt, bleibt als Rueckfall erhalten.
ARG SOUNDS_DE=https://web.archive.org/web/2021052209245
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip && rm -rf /var/lib/apt/lists/* \
 && cd /tmp \
 && curl -fsSL --retry 5 --retry-delay 10 -o core.zip \
      "${SOUNDS_DE}5id_/https://www.asterisksounds.org/sites/asterisksounds.org/files/sounds/de/download/asterisk-sounds-core-de-2.11.19.zip" \
 && curl -fsSL --retry 5 --retry-delay 10 -o extra.zip \
      "${SOUNDS_DE}6id_/https://www.asterisksounds.org/sites/asterisksounds.org/files/sounds/de/download/asterisk-sounds-extra-de-2.11.19.zip" \
 && printf '%s  %s\n' cbdef15430478270ff67f0f18ca7123630975df8953be3d650531bc90a5a14b6 core.zip \
      2a416b1d8d1b661d1aab29b020280f181b880909a06c30769612e96423f39aa7 extra.zip | sha256sum -c - \
 && S=/usr/share/asterisk/sounds/de \
 && unzip -qo core.zip -d "$S" && unzip -qo extra.zip -d "$S" && rm -f core.zip extra.zip \
 && find "$S" -name '*.sln16' | while read -r f; do b="${f%.sln16}"; rm -f "$b.gsm" "$b.wav" "$b.alaw" "$b.ulaw" "$b.g722"; done \
 && chown -R root:root "$S" && chmod -R a+rX "$S" \
 && apt-get purge -y unzip && apt-get autoremove -y

# Voicemail-Ansagen je waehlbarer Stimme (de_<stimme>, en_<stimme>, tools/ansagen_erzeugen.py); was fehlt, kommt aus de bzw. en
COPY ansagen/ /usr/share/asterisk/sounds/
RUN rm /usr/share/asterisk/sounds/texte.json /usr/share/asterisk/sounds/texte_en.json
# Ansagen aus Sprachpaketen (plugins.py): Asterisk sucht sie unter sounds/<kuerzel> und waehlt danach auch Zahlen und Datum. telrise
# legt sie im gemeinsamen Ordner ab. Ein Verweis je Kuerzel, damit ein neues Paket ohne Neustart gilt; ohne Paket zeigt er ins Leere.
RUN bash -c 'cd /usr/share/asterisk/sounds && for k in {a..z}{a..z}; do [ -e "$k" ] || [ -L "$k" ] || ln -s "/etc/asterisk/telrise/sprachen/ansagen/$k" "$k"; done'
COPY etc-anlage/ /opt/telrise/
COPY entrypoint.sh /entrypoint.sh
COPY vm-mail.py fax-mail.py aufnahme-fertig /usr/local/bin/
COPY sprachen/ /usr/local/share/telrise-sprachen/
RUN chmod 755 /usr/local/bin/vm-mail.py /usr/local/bin/fax-mail.py /usr/local/bin/aufnahme-fertig

COPY --from=aeap /res_aeap.so /tmp/res_aeap.so
RUN dpkg-query -W -f '${Version}' asterisk-modules | grep -q '^1:20\.6\.0~' \
 && mv /tmp/res_aeap.so "$(dpkg -L asterisk-modules | grep '/res_aeap\.so$')"

EXPOSE 5080/udp 40200-40399/udp
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD asterisk -rx "core show uptime" >/dev/null || exit 1
ENTRYPOINT ["/bin/bash", "/entrypoint.sh"]
