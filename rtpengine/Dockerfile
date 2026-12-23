# Medien-Anker für die Apps (Kamailio steuert ihn über das ng-Protokoll auf 127.0.0.1):
# SRTP (SDES) zu den iOS-Geräten, RTP zur CME. Nur Userspace-Weiterleitung, kein Kernelmodul.
# Debian 14 (forky): Eigene Portbereiche je Schnittstelle (RTP_INT_PORTS) kann rtpengine erst ab 13.5, trixie hat 12.5
FROM debian:forky-slim
ARG TELRISE_VERSION=1.0.0
LABEL org.opencontainers.image.version=$TELRISE_VERSION
ENV TELRISE_VERSION=$TELRISE_VERSION

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends rtpengine-daemon bind9-dnsutils iproute2 \
 && rm -rf /var/lib/apt/lists/*

COPY entrypoint.sh /usr/local/bin/rtpengine-entrypoint
RUN chmod +x /usr/local/bin/rtpengine-entrypoint

ENTRYPOINT ["/usr/local/bin/rtpengine-entrypoint"]
