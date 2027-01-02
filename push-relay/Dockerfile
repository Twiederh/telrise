FROM python:3.12-slim
ARG TELRISE_VERSION=1.0.0
LABEL org.opencontainers.image.version=$TELRISE_VERSION
ENV TELRISE_VERSION=$TELRISE_VERSION
WORKDIR /app
# WireGuard nur für den Support-Server (support.py, support-zentrale/)
RUN apt-get update \
 && apt-get install -y --no-install-recommends wireguard-tools iproute2 \
 && rm -rf /var/lib/apt/lists/*
# feste Versionen samt SHA-256 (tools/pakete_sperren.sh)
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
# alle Module des Relays (relay, pushenc, zentrale, weiterleitung); im Ordner liegen keine Tests
COPY *.py ./
# Gemeinsames Volume mit telrise (APNs-Schluessel, Secret, Status): gleiche Benutzer-ID wie dort (10001)
RUN useradd --system --uid 10001 --no-create-home relay \
 && mkdir -p /data /fehlversuche /wunsch && chown relay /data /fehlversuche /wunsch
VOLUME /data
USER relay
EXPOSE 8092 5072
CMD ["python", "-u", "relay.py"]
