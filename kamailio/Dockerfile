# SIP-Server für die Apps (ersetzt Flexisip): Registrar, Proxy zur CME, Push über telrise-push-relay.
# Medien (SRTP zu den iOS-Geräten, RTP zur CME) laufen über rtpengine (eigener Container, rtpengine/).
FROM debian:trixie
ARG TELRISE_VERSION=1.0.0
LABEL org.opencontainers.image.version=$TELRISE_VERSION
ENV TELRISE_VERSION=$TELRISE_VERSION

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      kamailio kamailio-extra-modules kamailio-utils-modules kamailio-json-modules kamailio-tls-modules \
      ca-certificates python3 \
      fail2ban nftables \
      wireguard-tools iproute2 iputils-ping \
      prosody lua-unbound \
 && rm -rf /var/lib/apt/lists/*

COPY kamailio.cfg.template /usr/local/share/kamailio/kamailio.cfg.template
COPY standort.cfg.template /usr/local/share/kamailio/standort.cfg.template
COPY rand.cfg.template /usr/local/share/kamailio/rand.cfg.template
COPY rand_tabellen.py standort_tabellen.py /usr/local/bin/
COPY passwd2htable.py /usr/local/bin/passwd2htable.py
COPY acme2pem.py /usr/local/bin/acme2pem.py
COPY entrypoint.sh /usr/local/bin/kamailio-entrypoint
# Dienst wg (Tunnel Zentrale <-> Standort-Proxy) läuft aus diesem Image: wg.sh zentrale | wg.sh standort
COPY wg.sh /usr/local/bin/wg.sh
# fail2ban für die Web-Ports, auch als eigener Dienst (Stack push-zentrale): f2b.sh dienst
COPY f2b.sh /usr/local/bin/f2b.sh
# Cisco 8941/8945: kein RTCP zum Telefon, sonst stürzt es bei Video ab
COPY rtcp_sperre.sh /usr/local/bin/rtcp_sperre.sh
COPY f2b_stand.py /usr/local/bin/f2b_stand.py
COPY standort_abruf.py /usr/local/bin/standort_abruf.py
COPY wg_hilfe.py /usr/local/bin/wg_hilfe.py
# Rand-Proxy als Portainer-Stack: Kopplung ohne install.sh, Weg vom vorhandenen Traefik in den Tunnel
COPY rand_koppeln.py rand_weg.py /usr/local/bin/
# Rand-Proxy: dritte Stelle für die Redundanz der beiden Telefon-Server (Dienst zeuge)
COPY rand_zeuge.py /usr/local/bin/rand_zeuge.py
# Rand-Proxy: Chat mit fremden XMPP-Servern (Prosody, nur Server-zu-Server)
COPY rand_xmpp.py /usr/local/bin/rand_xmpp.py
COPY prosody/mod_telrise_rand.lua /usr/local/lib/prosody-telrise/mod_telrise_rand.lua
# Rand-Proxy: automatisches Update (Dienst update), dafür Docker-CLI mit Compose wie im telrise-Image
COPY rand_update.py /usr/local/bin/rand_update.py
# Zentraler Push-Dienst: automatisches Update (Dienst update im Stack push-zentrale)
COPY push_update.py /usr/local/bin/push_update.py
COPY --from=docker:27.5.1-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker:27.5.1-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
RUN docker --version && docker compose version
# cosign prüft vor einem Update die Signatur der Images (rand_update.py, push_update.py): feste Version, gegen die SHA-256 aus
# cosign_checksums.txt des Releases geprüft
ARG COSIGN_VERSION=v3.1.7
ARG COSIGN_SHA256=51c91de4d1a42872db0067b48518175e8cb08f6c1d53c21bdc8cb1c552f53afe
RUN python3 -c "import hashlib, sys, urllib.request; \
d = urllib.request.urlopen('https://github.com/sigstore/cosign/releases/download/' + sys.argv[1] + '/cosign-linux-amd64', timeout=120).read(); \
h = hashlib.sha256(d).hexdigest(); \
assert h == sys.argv[2], 'cosign: SHA-256 ' + h; \
open('/usr/local/bin/cosign', 'wb').write(d)" "$COSIGN_VERSION" "$COSIGN_SHA256" \
 && chmod 755 /usr/local/bin/cosign && cosign version
RUN chmod +x /usr/local/bin/kamailio-entrypoint /usr/local/bin/wg.sh /usr/local/bin/f2b.sh /usr/local/bin/rtcp_sperre.sh

ENTRYPOINT ["/usr/local/bin/kamailio-entrypoint"]
