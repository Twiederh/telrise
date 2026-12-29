# Asterisk der Anlage hinter Kamailio (Ansagen deutsch)

# Asterisk aus den Quellen (bauen.sh), nur die Module aus etc-anlage/modules.conf. Bis 29.12. kam Asterisk 20.6.0 als
# Paket aus Ubuntu "universe": dort ohne Sicherheitspflege, ueber 100 offene CVE-Eintraege. Neue Version: die beiden ARG
# aendern; telrise meldet schwerwiegende Luecken der laufenden Version per Mail (cve_wache.py).
FROM ubuntu:24.04 AS bau
ARG ASTERISK_VERSION=22.12.0
ARG ASTERISK_SHA256=f8b2ba98aac6c4ff3376bc0a2868bea6ed577ca684efb7ec739ae6e8ce6e35e2
ENV DEBIAN_FRONTEND=noninteractive
COPY bauen.sh etc-anlage/modules.conf /bau/
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential pkg-config curl ca-certificates bzip2 patch xmlstarlet \
      libedit-dev uuid-dev libjansson-dev libxml2-dev libsqlite3-dev libssl-dev libsrtp2-dev libspandsp-dev libtiff-dev \
      libgsm1-dev zlib1g-dev libcap-dev \
 && bash /bau/bauen.sh "$ASTERISK_VERSION" "$ASTERISK_SHA256" /bau/modules.conf /ast-root

FROM ubuntu:24.04
ARG TELRISE_VERSION=1.0.0
LABEL org.opencontainers.image.version=$TELRISE_VERSION
ENV TELRISE_VERSION=$TELRISE_VERSION

ENV DEBIAN_FRONTEND=noninteractive TZ=Europe/Berlin
# Benutzer asterisk mit der UID von telrise (10001), damit beide die Volumes teilen koennen
# apt-get upgrade: Sicherheitsaktualisierungen der Distribution (OpenSSL, glibc ...) bei jedem Bau.
# Aus Ubuntu kommen nur noch Bibliotheken, Ansagen und die Standarddateien in /etc/asterisk (asterisk-config, Stand 20.6;
# was telrise braucht, ueberschreibt der Entrypoint aus etc-anlage). asterisk-prompt-de haengt am Paket asterisk und wird
# deshalb nur ausgepackt.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends libedit2 libjansson4 libxml2 libsqlite3-0 libssl3t64 libsrtp2-1 \
      libspandsp2t64 libtiff6 libgsm1 libuuid1 libcap2 \
      asterisk-config asterisk-core-sounds-en asterisk-moh-opsound-wav \
      iproute2 tzdata python3 ca-certificates libtiff-tools \
 && cd /tmp && apt-get download asterisk-prompt-de && dpkg-deb -x asterisk-prompt-de_*.deb / && rm -f asterisk-prompt-de_*.deb \
 && rm -rf /var/lib/apt/lists/* \
 && rm -f /etc/asterisk/stasis.conf && : > /etc/asterisk/websocket_client.conf \
 && groupadd -g 10001 asterisk && useradd -u 10001 -g 10001 -d /var/lib/asterisk -s /usr/sbin/nologin asterisk \
 && mkdir -p /var/lib/asterisk /var/spool/asterisk /var/log/asterisk /var/cache/asterisk
COPY --from=bau /ast-root/ /
RUN ldconfig && asterisk -V \
 && chown -R asterisk:asterisk /etc/asterisk /var/lib/asterisk /var/spool/asterisk /var/log/asterisk /var/cache/asterisk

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

EXPOSE 5080/udp 40200-40399/udp
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD asterisk -rx "core show uptime" >/dev/null || exit 1
ENTRYPOINT ["/bin/bash", "/entrypoint.sh"]
